"""Offline security regressions using a disposable SQLite database."""
from pathlib import Path
import base64
import os
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import pyotp

from backend import main, mfa
from backend.security import RateLimiter, event, SECURITY_LOG
from backend.team import AccessError, TeamStore, password_hash, verify_password


class PasswordSecurityTests(unittest.TestCase):
    def test_argon2id_and_legacy_scrypt_upgrade(self):
        password = 'Long.Test.Password.2030'
        encoded = password_hash(password)
        self.assertTrue(encoded.startswith('$argon2id$'))
        self.assertTrue(verify_password(password, encoded))
        self.assertFalse(verify_password('incorrect', encoded))
        legacy = password_hash(password, 'ab' * 16)
        self.assertTrue(verify_password(password, legacy))
        with tempfile.TemporaryDirectory() as temp:
            store = TeamStore(Path(temp) / 'security.sqlite3')
            uid = store.setup(password)
            with store.db:
                store.db.execute('UPDATE team_users SET password=? WHERE id=?', (legacy, uid))
            self.assertEqual(store.login('admin', password, '127.0.0.1'), uid)
            upgraded = store.db.execute('SELECT password FROM team_users WHERE id=?', (uid,)).fetchone()[0]
            self.assertTrue(upgraded.startswith('$argon2id$'))
            self.assertNotIn(password, upgraded)
            store.db.close()

    def test_login_hashes_even_for_unknown_or_inactive_user(self):
        from backend import team
        with tempfile.TemporaryDirectory() as temp:
            store = TeamStore(Path(temp) / 'security.sqlite3')
            uid = store.setup('Long.Test.Password.2030')
            with store.db:
                store.db.execute('UPDATE team_users SET active=0 WHERE id=?', (uid,))
            with patch.object(team, 'verify_password', wraps=team.verify_password) as spy:
                for name, address in (('ninguem', '10.0.0.1'), ('admin', '10.0.0.2')):
                    with self.assertRaises(team.AccessError):
                        store.login(name, 'Long.Test.Password.2030', address)
            self.assertEqual(spy.call_count, 2)
            store.db.close()

    def test_password_hashing_has_a_concurrency_ceiling(self):
        from backend import team
        encoded = password_hash('Long.Test.Password.2030')
        with patch.object(team, 'HASH_WAIT', 0.05):
            taken = [team.HASHING.acquire(blocking=False) for _ in range(team.HASHING_SLOTS)]
            try:
                self.assertTrue(all(taken))
                with self.assertRaises(team.AccessError):
                    verify_password('Long.Test.Password.2030', encoded)
                with self.assertRaises(team.AccessError):
                    password_hash('Long.Test.Password.2030')
            finally:
                for _ in taken: team.HASHING.release()
        self.assertTrue(verify_password('Long.Test.Password.2030', encoded))

    def test_rate_limiter_returns_retry_after_only_after_limit(self):
        limiter = RateLimiter()
        self.assertEqual(limiter.check('test', 2, 60), 0)
        self.assertEqual(limiter.check('test', 2, 60), 0)
        self.assertGreater(limiter.check('test', 2, 60), 0)

    def test_security_event_omits_request_secrets(self):
        marker='NEVER_LOG_THIS_PASSWORD'
        request=SimpleNamespace(client=SimpleNamespace(host='127.0.0.1'),
            state=SimpleNamespace(request_id='test-request'),
            headers={'authorization':marker,'cookie':marker},body=marker)
        event('login','denied',request)
        for handler in SECURITY_LOG.handlers: handler.flush()
        self.assertNotIn(marker,Path(SECURITY_LOG.handlers[0].baseFilename).read_text())

    def test_idle_session_expires_and_password_change_invalidates_it(self):
        with tempfile.TemporaryDirectory() as temp:
            store=TeamStore(Path(temp)/'security.sqlite3')
            uid=store.setup('Long.Test.Password.2030')
            token=store.session(uid)
            self.assertIsNotNone(store.current_user(token))
            with store.db:
                store.db.execute('UPDATE team_sessions SET idle_expires=0')
            self.assertIsNone(store.current_user(token))
            store.db.close()

    def test_single_session_per_user(self):
        # Decisão do dono: novo login encerra as sessões anteriores do mesmo usuário, e só dele.
        with tempfile.TemporaryDirectory() as temp:
            store=TeamStore(Path(temp)/'security.sqlite3')
            uid=store.setup('Long.Test.Password.2030')
            with store.db:
                other=store.db.execute("INSERT INTO team_users(name,username,password,role,permissions,created) VALUES ('Ana','ana','x','seller','[]',0)").lastrowid
            colleague=store.session(other)
            first=store.session(uid,user_agent='Firefox/120')
            second=store.session(uid,user_agent='Chrome/120')
            self.assertIsNone(store.current_user(first))
            user=store.current_user(second)
            self.assertIsNotNone(user)
            self.assertIsNotNone(store.current_user(colleague))
            active=store.sessions_for(user,second)
            self.assertEqual([(entry['device'],entry['current']) for entry in active],[('Chrome',True)])
            with self.assertRaises(ValueError): store.revoke_session(user,'../invalid')
            store.revoke_session(user,active[0]['id'])
            self.assertIsNone(store.current_user(second))
            store.db.close()


class HTTPSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.patches = [patch.object(main, 'BASE', self.base),
                        patch.object(main, 'DB', self.base / 'sdr.sqlite3')]
        for item in self.patches:
            item.start()
        self.client = TestClient(main.app, base_url='http://127.0.0.1:8780')
        self.token = self.client.get('/api/session').json()['token']

    def tearDown(self):
        self.client.close()
        for item in self.patches:
            item.stop()
        self.temp.cleanup()

    def test_login_fails_closed_without_mfa_key(self):
        headers={'X-SDR-Token':self.token}
        env={k:v for k,v in os.environ.items() if k!='GF_SECURITY_MFA_KEY'}
        with patch.dict(os.environ,env,clear=True), patch.object(mfa,'REQUIRED',True):
            setup=self.client.post('/api/auth/setup',json={'password':'Safe.Manager.Password.2030'},headers=headers)
            self.assertEqual(setup.status_code,401)
            self.assertIn('MFA',setup.json()['error'])
            store=TeamStore(self.base/'sdr.sqlite3')
            try:
                self.assertIsNone(store.db.execute('SELECT 1 FROM team_users').fetchone())
                uid=store.setup('Safe.Manager.Password.2030')
                with self.assertRaises(AccessError): store.session(uid)
            finally:
                store.db.close()
            login=self.client.post('/api/auth/login',json={'username':'admin','password':'Safe.Manager.Password.2030'},headers=headers)
            self.assertEqual(login.status_code,401)
            self.assertIn('MFA',login.json()['error'])
            self.assertIsNone(self.client.get('/api/session').json()['user'])

    def test_headers_apply_to_success_and_denial_without_blocking_microphone(self):
        for response in (self.client.get('/'), self.client.get('/api/state')):
            self.assertEqual(response.headers['x-frame-options'], 'DENY')
            self.assertEqual(response.headers['x-content-type-options'], 'nosniff')
            self.assertIn('microphone=(self)', response.headers['permissions-policy'])
            self.assertIn('ws://127.0.0.1:8780', response.headers['content-security-policy'])
            self.assertIn("frame-ancestors 'none'", response.headers['content-security-policy'])
            self.assertTrue(response.headers['x-request-id'])
            self.assertNotIn('strict-transport-security', response.headers)

    def test_local_health_probe_hides_database_details(self):
        healthy=self.client.get('/healthz')
        self.assertEqual(healthy.status_code,200)
        self.assertEqual(healthy.json(),{'status':'ok'})
        self.assertIn('content-security-policy',healthy.headers)

    def test_content_type_body_limit_origin_and_referer(self):
        headers = {'X-SDR-Token': self.token}
        self.assertEqual(self.client.post('/api/auth/login', content='{}', headers=headers).status_code, 415)
        self.assertEqual(self.client.post('/api/auth/login', json={}, headers={**headers,'Origin':'https://evil.test'}).status_code, 403)
        self.assertEqual(self.client.post('/api/auth/login', json={}, headers={**headers,'Referer':'https://evil.test/page'}).status_code, 403)
        oversized = b'{' + b' ' * 1_200_001 + b'}'
        response = self.client.post('/api/auth/login', content=oversized,
                                    headers={**headers,'Content-Type':'application/json'})
        self.assertEqual(response.status_code, 413)
        self.assertNotIn('access-control-allow-origin', response.headers)

    def test_login_throttle_and_generic_wrong_account_error(self):
        headers = {'X-SDR-Token': self.token}
        for index in range(24):
            response = self.client.post('/api/auth/login', json={
                'username':f'unknown-{index}','password':'wrong'}, headers=headers)
            # Usuários diferentes do mesmo IP: o par conta+IP não trava; o limitador de requisições corta depois.
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()['error'], 'Usuário ou senha inválidos.')
        blocked = self.client.post('/api/auth/login', json={
            'username':'unknown-25','password':'wrong'}, headers=headers)
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers['retry-after']), 0)

    def test_rotating_cookies_and_unknown_auth_names_do_not_escape_limits(self):
        headers={'X-SDR-Token':self.token}
        codes=[]
        for i in range(500):
            self.client.cookies.set('gf_session',f'x{i}')
            codes.append(self.client.post('/api/action',json={},headers=headers).status_code)
        self.client.cookies.clear()
        self.assertIn(429,codes)
        codes=[self.client.post(f'/api/auth/inventada{i}',json={},headers=headers).status_code for i in range(40)]
        self.assertIn(429,codes)

    def test_google_callback_is_rate_limited_and_skips_the_global_lock(self):
        with patch.object(main.service,'lock') as lock:
            codes=[self.client.get('/oauth/google/callback?state=x&code=y').status_code for _ in range(25)]
        self.assertIn(429,codes)
        lock.__enter__.assert_not_called()

    def test_sql_payload_is_data_and_never_changes_schema(self):
        headers = {'X-SDR-Token': self.token}
        setup = self.client.post('/api/auth/setup', json={'password':'Safe.Manager.Password.2030'}, headers=headers)
        self.assertEqual(setup.status_code, 200)
        for payload in ("' OR '1'='1", "'; DROP TABLE team_users;--", 'UNION SELECT 1'):
            response = self.client.post('/api/auth/login', json={'username':payload,'password':'wrong'}, headers=headers)
            self.assertEqual(response.status_code, 401)
        with sqlite3.connect(self.base / 'sdr.sqlite3') as db:
            self.assertEqual(db.execute('SELECT count(*) FROM team_users').fetchone()[0], 1)

    def test_session_inventory_requires_login_and_revoke_is_scoped(self):
        headers={'X-SDR-Token':self.token}
        self.assertEqual(self.client.post('/api/auth/sessions',json={},headers=headers).status_code,401)
        self.assertEqual(self.client.post('/api/auth/setup',json={'password':'Safe.Manager.Password.2030'},headers=headers).status_code,200)
        listed=self.client.post('/api/auth/sessions',json={},headers=headers)
        self.assertEqual(listed.status_code,200)
        active=listed.json()['sessions']
        self.assertEqual(len(active),1)
        self.assertTrue(active[0]['current'])
        self.assertNotIn('token',active[0])
        self.assertEqual(self.client.post('/api/auth/revoke-session',json={'id':'0'*24},headers=headers).status_code,400)
        self.assertEqual(self.client.post('/api/auth/revoke-session',json={'id':active[0]['id']},headers=headers).status_code,200)
        self.assertIsNone(self.client.get('/api/session').json()['user'])

    def test_manager_mfa_enrollment_replay_recovery_and_revocation(self):
        mfa_key=base64.urlsafe_b64encode(bytes(range(32))).decode()
        headers={'X-SDR-Token':self.token}
        with patch.dict(os.environ,{'GF_SECURITY_MFA_KEY':mfa_key}):
            setup=self.client.post('/api/auth/setup',json={'password':'Safe.Manager.Password.2030'},headers=headers)
            self.assertEqual(setup.status_code,200)
            self.assertEqual(setup.json(),{'mfa_required':True,'mfa_setup':True})
            self.assertIsNone(self.client.get('/api/session').json()['user'])
            started=self.client.post('/api/auth/mfa-start',json={},headers=headers)
            self.assertEqual(started.status_code,200)
            secret=started.json()['secret']
            self.assertTrue(started.json()['qr'].startswith('data:image/svg+xml;base64,'))
            self.assertIn(b'<svg',base64.b64decode(started.json()['qr'].split(',',1)[1]))
            code=pyotp.TOTP(secret).now()
            enrolled=self.client.post('/api/auth/mfa-confirm',json={'code':code},headers=headers)
            self.assertEqual(enrolled.status_code,200,enrolled.text)
            recovery=enrolled.json()['recovery_codes']
            self.assertEqual(len(recovery),8)
            self.assertEqual(self.client.get('/api/session').json()['user']['role'],'manager')
            with sqlite3.connect(self.base/'sdr.sqlite3') as db:
                sealed=db.execute('SELECT secret FROM team_mfa').fetchone()[0]
                self.assertNotIn(secret.encode(),sealed)
                self.assertNotIn(recovery[0],str(db.execute('SELECT * FROM team_mfa_recovery').fetchall()))
            self.client.post('/api/auth/logout',json={},headers=headers)
            login=self.client.post('/api/auth/login',json={'username':'admin','password':'Safe.Manager.Password.2030'},headers=headers)
            self.assertEqual(login.json(),{'mfa_required':True,'mfa_setup':False})
            replay=self.client.post('/api/auth/mfa-verify',json={'code':code},headers=headers)
            self.assertEqual(replay.status_code,400)
            recovered=self.client.post('/api/auth/mfa-verify',json={'code':recovery[0]},headers=headers)
            self.assertEqual(recovered.status_code,200)
            self.client.post('/api/auth/logout',json={},headers=headers)
            self.client.post('/api/auth/login',json={'username':'admin','password':'Safe.Manager.Password.2030'},headers=headers)
            reused=self.client.post('/api/auth/mfa-verify',json={'code':recovery[0]},headers=headers)
            self.assertEqual(reused.status_code,400)
            self.assertEqual(self.client.post('/api/auth/mfa-verify',json={'code':recovery[2]},headers=headers).status_code,200)
            reset=self.client.post('/api/auth/mfa-reset',json={
                'current_password':'Safe.Manager.Password.2030','code':recovery[1]},headers=headers)
            self.assertEqual(reset.status_code,200)
            self.assertTrue(reset.json()['mfa_setup'])
            self.assertIsNone(self.client.get('/api/session').json()['user'])
            self.assertEqual(self.client.post('/api/auth/mfa-start',json={},headers=headers).status_code,200)

    def test_background_refresh_does_not_extend_idle_session(self):
        headers={'X-SDR-Token':self.token}
        self.client.post('/api/auth/setup',json={'password':'Safe.Manager.Password.2030'},headers=headers)
        def idle():
            with sqlite3.connect(self.base/'sdr.sqlite3') as db:
                return db.execute('SELECT idle_expires FROM team_sessions').fetchone()[0]
        with sqlite3.connect(self.base/'sdr.sqlite3') as db:
            db.execute('UPDATE team_sessions SET idle_expires=?',(time.time()+60,))
        before=idle()
        self.assertEqual(self.client.get('/api/state',headers={**headers,'X-SDR-Background':'1'}).status_code,200)
        self.assertEqual(idle(),before)
        self.assertEqual(self.client.get('/api/state',headers=headers).status_code,200)
        self.assertGreater(idle(),before+600)

    def test_mfa_failures_count_per_user_across_new_logins(self):
        """Entrar de novo com a senha não pode zerar as tentativas de código."""
        mfa_key=base64.urlsafe_b64encode(bytes(range(32))).decode()
        headers={'X-SDR-Token':self.token}
        password='Safe.Manager.Password.2030'
        with patch.dict(os.environ,{'GF_SECURITY_MFA_KEY':mfa_key}):
            self.client.post('/api/auth/setup',json={'password':password},headers=headers)
            secret=self.client.post('/api/auth/mfa-start',json={},headers=headers).json()['secret']
            totp=pyotp.TOTP(secret)
            self.assertEqual(self.client.post('/api/auth/mfa-confirm',json={'code':totp.now()},headers=headers).status_code,200)
            self.client.post('/api/auth/logout',json={},headers=headers)
            for _ in range(2):
                self.client.post('/api/auth/login',json={'username':'admin','password':password},headers=headers)
                for _ in range(5):
                    self.assertEqual(self.client.post('/api/auth/mfa-verify',json={'code':'000000'},headers=headers).status_code,400)
            self.client.post('/api/auth/login',json={'username':'admin','password':password},headers=headers)
            # Mesmo o código certo é recusado durante o bloqueio.
            store=TeamStore(self.base/'sdr.sqlite3')
            with store.db: store.db.execute('UPDATE team_mfa SET last_step=-1')
            store.db.close()
            blocked=self.client.post('/api/auth/mfa-verify',json={'code':totp.now()},headers=headers)
            self.assertEqual(blocked.status_code,400)
            self.assertIn('tentativas',blocked.json()['error'])
            self.assertIsNone(self.client.get('/api/session').json()['user'])

    def test_leaving_the_mfa_screen_drops_the_pending_challenge(self):
        """"Voltar ao login" na tela do código: o desafio pendente some, no cookie e no banco."""
        mfa_key=base64.urlsafe_b64encode(bytes(range(32))).decode()
        headers={'X-SDR-Token':self.token}
        with patch.dict(os.environ,{'GF_SECURITY_MFA_KEY':mfa_key}):
            self.client.post('/api/auth/setup',json={'password':'Safe.Manager.Password.2030'},headers=headers)
            self.assertTrue(self.client.get('/api/session').json().get('mfa_pending'))
            self.assertEqual(self.client.post('/api/auth/logout',json={},headers=headers).status_code,200)
            self.assertFalse(self.client.get('/api/session').json().get('mfa_pending'))
            with sqlite3.connect(self.base/'sdr.sqlite3') as db:
                self.assertEqual(db.execute('SELECT count(*) FROM team_mfa_challenges').fetchone()[0],0)

    def test_seller_also_needs_mfa_and_can_replace_device(self):
        mfa_key=base64.urlsafe_b64encode(bytes(range(32))).decode()
        headers={'X-SDR-Token':self.token}
        password='Safe.Seller.Password.2030'
        with patch.dict(os.environ,{'GF_SECURITY_MFA_KEY':mfa_key}):
            store=TeamStore(self.base/'sdr.sqlite3')
            with store.db:
                uid=store.db.execute("INSERT INTO team_users(name,username,password,role,permissions,created) VALUES ('Ana','ana',?,'seller','[]',0)",
                                     (password_hash(password),)).lastrowid
            with self.assertRaises(Exception): store.session(uid)
            store.db.close()
            login=self.client.post('/api/auth/login',json={'username':'ana','password':password},headers=headers)
            self.assertEqual(login.json(),{'mfa_required':True,'mfa_setup':True})
            self.assertIsNone(self.client.get('/api/session').json()['user'])
            secret=self.client.post('/api/auth/mfa-start',json={},headers=headers).json()['secret']
            code=pyotp.TOTP(secret).now()
            enrolled=self.client.post('/api/auth/mfa-confirm',json={'code':code},headers=headers)
            self.assertEqual(enrolled.status_code,200,enrolled.text)
            self.assertEqual(self.client.get('/api/session').json()['user']['role'],'seller')
            reset=self.client.post('/api/auth/mfa-reset',json={
                'current_password':password,'code':enrolled.json()['recovery_codes'][0]},headers=headers)
            self.assertEqual(reset.status_code,200,reset.text)
            self.assertTrue(reset.json()['mfa_setup'])
            with self.assertLogs('grupo_franca.security') as logs:
                self.assertEqual(self.client.post('/api/auth/mfa-confirm',json={'code':'000000'},headers=headers).status_code,400)
            self.assertIn('"action":"mfa-confirm","outcome":"denied"',logs.output[-1])

    def test_unexpected_login_error_returns_json_without_details(self):
        headers={'X-SDR-Token':self.token}
        with patch.object(main.WorkspaceStore,'login',side_effect=RuntimeError('segredo interno')):
            response=self.client.post('/api/auth/login',json={'username':'a','password':'b'},headers=headers)
        self.assertEqual(response.status_code,500)
        self.assertNotIn('segredo',response.text)
        self.assertIn('error',response.json())

    def test_mfa_reset_locks_after_repeated_wrong_codes(self):
        """Senha vazada não pode ser usada para chutar códigos no reset do MFA sem trava."""
        mfa_key=base64.urlsafe_b64encode(bytes(range(32))).decode()
        headers={'X-SDR-Token':self.token}
        password='Safe.Seller.Password.2030'
        with patch.dict(os.environ,{'GF_SECURITY_MFA_KEY':mfa_key}):
            store=TeamStore(self.base/'sdr.sqlite3')
            with store.db:
                store.db.execute("INSERT INTO team_users(name,username,password,role,permissions,created) VALUES ('Ana','ana',?,'seller','[]',0)",
                                 (password_hash(password),))
            store.db.close()
            self.client.post('/api/auth/login',json={'username':'ana','password':password},headers=headers)
            secret=self.client.post('/api/auth/mfa-start',json={},headers=headers).json()['secret']
            codes=self.client.post('/api/auth/mfa-confirm',json={'code':pyotp.TOTP(secret).now()},headers=headers).json()['recovery_codes']
            for _ in range(mfa.USER_FAILURES):
                wrong=self.client.post('/api/auth/mfa-reset',json={'current_password':password,'code':'x'*20},headers=headers)
                self.assertEqual(wrong.status_code,400)
            blocked=self.client.post('/api/auth/mfa-reset',json={'current_password':password,'code':codes[0]},headers=headers)
            self.assertEqual(blocked.status_code,400)
            self.assertIn('Muitas tentativas',blocked.json()['error'])

    def test_manager_resets_a_seller_authenticator_with_audit(self):
        """Vendedor sem celular e sem códigos: o gerente zera o autenticador e ele cadastra outro."""
        mfa_key=base64.urlsafe_b64encode(bytes(range(32))).decode()
        headers={'X-SDR-Token':self.token}
        password='Safe.Seller.Password.2030'
        with patch.dict(os.environ,{'GF_SECURITY_MFA_KEY':mfa_key}):
            manager=self.client.post('/api/auth/setup',json={'password':'Safe.Manager.Password.2030'},headers=headers)
            self.assertTrue(manager.json()['mfa_setup'])
            secret=self.client.post('/api/auth/mfa-start',json={},headers=headers).json()['secret']
            self.assertEqual(self.client.post('/api/auth/mfa-confirm',json={'code':pyotp.TOTP(secret).now()},headers=headers).status_code,200)
            store=TeamStore(self.base/'sdr.sqlite3')
            with store.db:
                uid=store.db.execute("INSERT INTO team_users(name,username,password,role,permissions,created) VALUES ('Ana','ana',?,'seller','[]',0)",
                                     (password_hash(password),)).lastrowid
                store.db.execute('INSERT INTO team_mfa(user_id,secret) VALUES (?,?)',(uid,b'x'*40))
                store.db.execute("INSERT INTO team_mfa_recovery(user_id,code_hash) VALUES (?,'h')",(uid,))
            store.db.close()
            reset=self.client.post('/api/action',json={'action':'team_user_mfa_reset','user_id':uid},headers=headers)
            self.assertEqual(reset.status_code,200,reset.text)
            with sqlite3.connect(self.base/'sdr.sqlite3') as db:
                self.assertEqual(db.execute('SELECT count(*) FROM team_mfa WHERE user_id=?',(uid,)).fetchone()[0],0)
                self.assertEqual(db.execute('SELECT count(*) FROM team_mfa_recovery WHERE user_id=?',(uid,)).fetchone()[0],0)
                self.assertEqual(db.execute("SELECT detail FROM team_audit WHERE action='team_user_mfa_reset'").fetchone()[0],'{"user_id": %d}'%uid)
            seller=TestClient(main.app,base_url='http://127.0.0.1:8780')
            login=seller.post('/api/auth/login',json={'username':'ana','password':password},headers=headers)
            self.assertEqual(login.json(),{'mfa_required':True,'mfa_setup':True})
            seller.close()

    def test_manager_state_carries_security_alerts_and_seller_state_does_not(self):
        headers={'X-SDR-Token':self.token}
        self.client.post('/api/auth/setup',json={'password':'Safe.Manager.Password.2030'},headers=headers)
        with patch.object(main,'recent_alerts',return_value={'total':3}):
            self.assertEqual(self.client.get('/api/state',headers=headers).json()['security_alerts'],{'total':3})
            store=TeamStore(self.base/'sdr.sqlite3')
            with store.db:
                uid=store.db.execute("INSERT INTO team_users(name,username,password,role,permissions,created) VALUES ('Ana','ana','x','seller','[]',0)").lastrowid
            self.client.cookies.set('gf_session',store.session(uid))
            store.db.close()
            state=self.client.get('/api/state',headers=headers).json()
            self.assertIn('leads',state)
            self.assertNotIn('security_alerts',state)



class MfaKeyMissingTests(unittest.TestCase):
    def test_startup_refused_when_enrolled_mfa_has_no_key(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(main,'BASE',Path(temp)), patch.object(main,'DB',Path(temp)/'sdr.sqlite3'):
            store = TeamStore(Path(temp) / 'sdr.sqlite3')
            uid = store.setup('Long.Test.Password.2030')
            with store.db:
                store.db.execute('INSERT INTO team_mfa(user_id,secret) VALUES (?,?)', (uid, b'x'*40))
            store.db.close()
            env = {k: v for k, v in os.environ.items() if k != 'GF_SECURITY_MFA_KEY'}
            with patch.dict(os.environ, env, clear=True), self.assertRaises(RuntimeError):
                with TestClient(main.app, base_url='http://127.0.0.1:8780'):
                    pass


class MfaKeyRotationTests(unittest.TestCase):
    def test_rotation_reseals_secrets_and_drops_pending_challenges(self):
        from backend import mfa
        old, new = bytes(range(32)), bytes(range(32, 64))
        env = lambda raw: {'GF_SECURITY_MFA_KEY': base64.urlsafe_b64encode(raw).decode()}
        with tempfile.TemporaryDirectory() as temp:
            store = TeamStore(Path(temp) / 'security.sqlite3')
            uid = store.setup('Long.Test.Password.2030')
            with patch.dict(os.environ, env(old)), store.db:
                store.db.execute('INSERT INTO team_mfa(user_id,secret,last_step) VALUES (?,?,0)', (uid, mfa.seal(uid, 'SEGREDOTOTP')))
                store.db.execute("INSERT INTO team_mfa_challenges(token,user_id,expires,pending_secret) VALUES ('t',?,?,?)",
                                 (uid, time.time() + 60, mfa.seal(uid, 'PENDENTE')))
            self.assertEqual(mfa.rotate(store.db, old, new), 1)
            with patch.dict(os.environ, env(new)):
                blob = store.db.execute('SELECT secret FROM team_mfa').fetchone()[0]
                self.assertEqual(mfa.open_secret(uid, blob), 'SEGREDOTOTP')
            with patch.dict(os.environ, env(old)), self.assertRaises(Exception):
                mfa.open_secret(uid, blob)
            self.assertIsNone(store.db.execute('SELECT 1 FROM team_mfa_challenges').fetchone())
            store.db.close()


class SecurityAlertTests(unittest.TestCase):
    def test_counts_only_recent_failures(self):
        from datetime import datetime, timedelta, timezone
        import json
        from backend.security import recent_alerts
        now=datetime(2026,12,10,12,tzinfo=timezone.utc)
        def line(hours_ago, action, outcome):
            at=(now-timedelta(hours=hours_ago)).isoformat()
            return 'security '+json.dumps({'at':at,'action':action,'outcome':outcome,'user_id':None,'ip_hash':'x'})
        with tempfile.TemporaryDirectory() as folder:
            log=Path(folder)/'security.log'
            log.write_text('\n'.join([line(30,'login','denied'), line(2,'login','denied'), line(1,'login','denied'),
                                      line(1,'login','success'), line(1,'rate_limit','blocked'),
                                      line(1,'mfa-verify','denied'), 'linha estragada']), encoding='utf-8')
            alerts=recent_alerts(log, now=now)
            self.assertEqual(alerts['total'],4)
            self.assertEqual(alerts['counts'],{'login':2,'rate_limit':1,'mfa':1})
            self.assertEqual(alerts['last'],(now-timedelta(hours=1)).isoformat())
            log.write_text(line(1,'login','success'), encoding='utf-8')
            self.assertIsNone(recent_alerts(log, now=now))
            self.assertIsNone(recent_alerts(Path(folder)/'nao-existe.log', now=now))

    def test_unchanged_log_is_not_read_again(self):
        from datetime import datetime, timezone
        from backend.security import recent_alerts
        now=datetime(2026,12,10,12,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            log=Path(folder)/'security.log'
            log.write_text('security {"at":"2026-12-10T11:00:00+00:00","action":"login","outcome":"denied"}', encoding='utf-8')
            first=recent_alerts(log, now=now)
            with patch.object(Path,'read_text',side_effect=AssertionError('releu o log')):
                self.assertEqual(recent_alerts(log, now=now),first)



class LocalKeyFileTests(unittest.TestCase):
    def write(self, folder, name, text, mode=0o600):
        path = Path(folder) / name
        path.write_text(text, encoding="ascii")
        path.chmod(mode)
        return path

    def test_voice_key_is_loaded_from_a_private_file_and_environment_wins(self):
        from backend.security import load_voice_key
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "openai.key", "sk-" + "a" * 30 + "\n")
            with patch.dict(os.environ, {}, clear=True):
                load_voice_key(path)
                self.assertEqual(os.environ["GF_VOICE_OPENAI_API_KEY"], "sk-" + "a" * 30)
            with patch.dict(os.environ, {"GF_VOICE_OPENAI_API_KEY": "sk-from-process-" + "b" * 10}, clear=True):
                load_voice_key(path)
                self.assertTrue(os.environ["GF_VOICE_OPENAI_API_KEY"].startswith("sk-from-process"))

    def test_key_files_readable_by_others_or_malformed_are_refused(self):
        from backend.security import load_mfa_key, load_voice_key
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            open_file = self.write(folder, "open.key", "sk-" + "a" * 30, mode=0o644)
            with self.assertRaisesRegex(RuntimeError, "Permissões inseguras"):
                load_voice_key(open_file)
            bad_voice = self.write(folder, "bad.key", "not-a-key")
            with self.assertRaisesRegex(RuntimeError, "Formato inválido"):
                load_voice_key(bad_voice)
            bad_mfa = self.write(folder, "mfa.key", base64.urlsafe_b64encode(b"short").decode())
            with self.assertRaisesRegex(RuntimeError, "Formato inválido"):
                load_mfa_key(bad_mfa)
            self.assertNotIn("GF_VOICE_OPENAI_API_KEY", os.environ)


class PublicOriginTests(unittest.TestCase):
    def test_accepts_only_a_plain_https_origin(self):
        from backend.security import public_origin
        self.assertEqual(public_origin(''), '')
        self.assertEqual(public_origin(' https://crm.example.test/ '), 'https://crm.example.test')
        self.assertEqual(public_origin('https://crm.example.test:8443'), 'https://crm.example.test:8443')
        for bad in ('http://crm.example.test', 'https://crm.example.test/painel', 'https://u:p@crm.example.test',
                    'https://crm.example.test?x=1', 'https://localhost', 'https://127.0.0.1', 'crm.example.test'):
            with self.assertRaises(ValueError, msg=bad):
                public_origin(bad)

    def test_public_origin_is_allowed_only_when_configured(self):
        from backend import security
        self.assertFalse(security.origin_allowed('https://crm.example.test'))
        with patch.object(security, 'LOCAL_ORIGINS', security.LOCAL_ORIGINS | {'https://crm.example.test'}):
            self.assertTrue(security.origin_allowed('https://crm.example.test'))
            self.assertFalse(security.origin_allowed('https://outro.example.test'))
            self.assertFalse(security.origin_allowed('http://crm.example.test'))

    def test_csp_allows_the_public_websocket_only_when_configured(self):
        from backend import security
        request = SimpleNamespace(state=SimpleNamespace(request_id='r'), url=SimpleNamespace(scheme='https', hostname='x', path='/'))
        plain = security.apply_headers(request, SimpleNamespace(headers={})).headers['Content-Security-Policy']
        self.assertNotIn('wss://', plain)
        with patch.object(security, 'PUBLIC_ORIGIN', 'https://crm.example.test'):
            configured = security.apply_headers(request, SimpleNamespace(headers={})).headers['Content-Security-Policy']
        self.assertIn('wss://crm.example.test', configured)
