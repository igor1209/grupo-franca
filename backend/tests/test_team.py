from contextlib import closing
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend import main, whatsapp
from backend.team import TeamStore, DEFAULT_PERMISSIONS, AccessError, Throttled

class TeamAPITests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.patches=[patch.object(main,'BASE',self.base),patch.object(main,'DB',self.base/'sdr.sqlite3')]
        for p in self.patches:p.start()
        self.manager=TestClient(main.app,base_url='http://127.0.0.1:8780')
        self.manager.__enter__()
        self.headers={'X-SDR-Token':self.manager.get('/api/session').json()['token']}
        self.assertEqual(self.manager.post('/api/auth/setup',json={'password':'Manager.Password.2030'},headers=self.headers).status_code,200)
        self.a=self.add_user('Ana','ana')
        self.b=self.add_user('Bia','bia')
        self.ana=TestClient(main.app,base_url='http://127.0.0.1:8780')
        self.bia=TestClient(main.app,base_url='http://127.0.0.1:8780')
        for client,name in [(self.ana,'ana'),(self.bia,'bia')]:
            self.assertEqual(client.post('/api/auth/login',json={'username':name,'password':'Employee.Password.2030'},headers=self.headers).status_code,200)
            self.assertEqual(client.post('/api/auth/password',json={'current_password':'Employee.Password.2030','password':'Changed.Password.2030'},headers=self.headers).status_code,200)
        self.la=self.post(self.ana,{'action':'gf_profile','name':'Cliente Ana','email':'ana@example.test','company':'A','origin':'Outbound','target':'B2B'}).json()['id']
        self.lb=self.post(self.bia,{'action':'gf_profile','name':'Cliente Bia','email':'bia@example.test','company':'B','origin':'Outbound','target':'B2B'}).json()['id']

    def tearDown(self):
        self.ana.close();self.bia.close()
        self.manager.__exit__(None,None,None)
        for p in self.patches:p.stop()
        self.temp.cleanup()

    def post(self,client,data):return client.post('/api/action',json=data,headers=self.headers)
    def state(self,client):return client.get('/api/state',headers=self.headers).json()
    def add_user(self,name,username):
        response=self.post(self.manager,{'action':'team_user_create','name':name,'username':username,'password':'Employee.Password.2030','permissions':DEFAULT_PERMISSIONS})
        self.assertEqual(response.status_code,200,response.text)
        return response.json()['id']

    def test_one_manager_and_required_login(self):
        guest=TestClient(main.app,base_url='http://127.0.0.1:8780')
        self.assertEqual(guest.get('/api/state',headers=self.headers).status_code,401)
        self.assertEqual(guest.post('/api/auth/setup',json={'password':'Other.Password.2030'},headers=self.headers).status_code,400)
        self.assertNotIn('password',self.manager.get('/api/session').text)
        self.assertEqual(self.state(self.manager)['config']['provider'],'França IA')
        guest.close()

    def test_seller_mail_is_not_pushed_out_by_other_portfolios(self):
        from backend.team import TeamStore
        store=TeamStore(main.DB)
        row="INSERT INTO gf_mail(lead_id,direction,recipient,subject,body,mode,status,external_id,created,updated) VALUES (?,'out','x@example.test',?,'x','manual','draft',?,?,?)"
        try:
            with store.db:
                store.db.execute(row,(self.la,'Meu','m0','2020-01-01','2020-01-01'))
                for i in range(310): store.db.execute(row,(self.lb,'x',f'b{i}','2030-01-01','2030-01-01'))
        finally: store.db.close()
        self.assertIn('Meu',[m['subject'] for m in self.state(self.ana)['commercial']['mail']])

    def test_session_lookup_runs_off_the_event_loop(self):
        import asyncio
        from backend.team import TeamStore
        real=TeamStore.current_user
        seen=[]
        def check(store,*args,**kwargs):
            try: asyncio.get_running_loop(); seen.append('loop')
            except RuntimeError: seen.append('thread')
            return real(store,*args,**kwargs)
        with patch.object(TeamStore,'current_user',check):
            self.state(self.ana)
        self.assertEqual(set(seen),{'thread'})

    def test_state_query_count_does_not_grow_with_contacts(self):
        from backend.team import TeamStore, scoped_state
        def count(store):
            seen=[]; store.db.set_trace_callback(seen.append)
            try: scoped_state(store,store.db.execute("SELECT * FROM team_users WHERE role='manager'").fetchone() and {**dict(store.db.execute("SELECT * FROM team_users WHERE role='manager'").fetchone()),'permissions':{}})
            finally: store.db.set_trace_callback(None)
            return len(seen)
        store=TeamStore(main.DB)
        try:
            before=count(store)
            for i in range(200): store.create(f'C{i}','',f'c{i}@example.test')
            after=count(store)
        finally: store.db.close()
        self.assertLess(after-before,20)

    def test_unchanged_state_answers_304(self):
        first=self.ana.get('/api/state',headers=self.headers)
        tag=first.headers['etag']
        same=self.ana.get('/api/state',headers={**self.headers,'If-None-Match':tag})
        self.assertEqual(same.status_code,304)
        self.assertTrue(same.headers['x-sdr-now'])
        self.post(self.ana,{'action':'notes','id':self.la,'notes':'mudou','followup':''})
        self.assertEqual(self.ana.get('/api/state',headers={**self.headers,'If-None-Match':tag}).status_code,200)

    def test_seller_sees_only_whether_automatic_ai_is_on(self):
        connections=self.state(self.ana)['commercial']['connections']
        self.assertEqual(connections['automation'],{'enabled':False})
        self.assertEqual(connections['values'],{})

    def test_state_tells_the_panel_that_telephony_is_off(self):
        self.assertIs(self.state(self.ana)['telephony_hold'],True)

    def test_action_does_not_reveal_whether_a_foreign_lead_exists(self):
        other=self.post(self.ana,{'action':'notes','id':self.lb,'notes':'x','followup':''})
        missing=self.post(self.ana,{'action':'notes','id':999999,'notes':'x','followup':''})
        self.assertEqual((other.status_code,other.json()),(missing.status_code,missing.json()))

    def test_portfolios_are_filtered_and_cannot_be_read_directly(self):
        self.assertEqual([l['id'] for l in self.state(self.ana)['leads']],[self.la])
        self.assertEqual(self.state(self.ana)['team']['stages'][str(self.la)],'new')
        self.assertEqual({l['id'] for l in self.state(self.manager)['leads']},{self.la,self.lb})
        # Contato de outra carteira responde igual a um inexistente: não revela quais IDs existem.
        other=self.ana.get('/api/contact?id='+str(self.lb),headers=self.headers)
        missing=self.ana.get('/api/contact?id=999999',headers=self.headers)
        self.assertEqual((other.status_code,other.json()),(missing.status_code,missing.json()))
        self.assertEqual(other.status_code,404)
        self.assertNotIn('Cliente Bia',json.dumps(self.state(self.ana)))
        self.assertEqual(self.post(self.ana,{'action':'notes','id':self.lb,'notes':'invadido'}).status_code,403)
        self.assertEqual(self.post(self.ana,{'action':'team_move','id':self.lb,'stage':'won'}).status_code,403)

    def test_seller_cannot_manage_or_change_agent(self):
        for action in ['team_user_create','team_user_update','team_assign','team_management','config','gf_credentials','gf_automation','gf_example','gf_train','gf_knowledge','gf_mail_poll','unknown_new_action']:
            response=self.post(self.ana,{'action':action,'id':self.la,'enabled':False})
            self.assertEqual(response.status_code,403,(action,response.text))
        self.assertEqual(self.post(self.ana,{'action':'gf_import_preview','content':'Nome\nJoão'}).status_code,403)

    def test_move_preserves_ai_phase_and_does_not_create_meeting(self):
        for stage in ['contacted','qualified','meeting','proposal','won']:
            r=self.post(self.ana,{'action':'team_move','id':self.la,'stage':stage})
            self.assertEqual(r.status_code,200,r.text)
        state=self.state(self.ana)
        self.assertEqual(state['leads'][0]['phase'],'opening')
        self.assertEqual(state['meetings'],[])
        self.assertEqual(state['team']['stages'][str(self.la)],'won')
        report=self.post(self.manager,{'action':'team_management','start':'2000-01-01','end':'2100-01-01'}).json()
        row=next(r for r in report['rows'] if r['user']['id']==self.a)
        self.assertEqual(row['wins'],1)
        self.assertEqual(row['meetings'],0)
        metrics=self.post(self.ana,{'action':'gf_metrics','start':'2000-01-01','end':'2100-01-01'}).json()
        self.assertEqual(metrics['counts']['won'],1)
        self.post(self.ana,{'action':'team_move','id':self.la,'stage':'proposal'})
        report=self.post(self.manager,{'action':'team_management','start':'2000-01-01','end':'2100-01-01'}).json()
        self.assertEqual(next(r['wins'] for r in report['rows'] if r['user']['id']==self.a),0)
        self.assertEqual(self.post(self.ana,{'action':'gf_metrics','start':'2000-01-01','end':'2100-01-01'}).json()['counts']['won'],0)

    def test_reassignment_changes_visibility_and_records_actor(self):
        self.assertEqual(self.post(self.manager,{'action':'team_assign','id':self.la,'user_id':self.b}).status_code,200)
        self.assertEqual(self.state(self.ana)['leads'],[])
        self.assertEqual(len(self.state(self.bia)['leads']),2)
        self.assertEqual(self.post(self.ana,{'action':'team_move','id':self.la,'stage':'contacted'}).status_code,403)
        self.assertEqual(self.state(self.bia)['workspace']['meta'][str(self.la)]['owner'],'Bia')
        report=self.post(self.manager,{'action':'team_management','start':'2000-01-01','end':'2100-01-01'}).json()
        record=next(r for r in report['audit'] if r['action']=='team_assign')
        self.assertEqual(record['actor'],'Gerente')

    def test_blocked_lead_stays_blocked(self):
        self.post(self.ana,{'action':'block','id':self.la})
        self.assertEqual(self.post(self.ana,{'action':'team_move','id':self.la,'stage':'won'}).status_code,400)
        self.assertEqual(self.state(self.ana)['leads'][0]['blocked'],1)

    def test_permission_revocation_and_deactivation_invalidate_session(self):
        self.assertEqual(self.post(self.manager,{'action':'team_user_update','user_id':self.a,'target':12}).status_code,200)
        self.assertEqual(self.ana.get('/api/state',headers=self.headers).status_code,200)  # só a meta: continua conectada
        self.post(self.manager,{'action':'team_user_update','user_id':self.a,'permissions':[],'active':True})
        self.assertEqual(self.ana.get('/api/state',headers=self.headers).status_code,401)
        self.ana.post('/api/auth/login',json={'username':'ana','password':'Changed.Password.2030'},headers=self.headers)
        self.assertEqual(self.post(self.ana,{'action':'notes','id':self.la,'notes':'x'}).status_code,403)
        self.assertEqual(self.ana.get('/api/contact?id='+str(self.la),headers=self.headers).status_code,200)
        self.post(self.manager,{'action':'team_user_update','user_id':self.a,'permissions':[],'active':False})
        self.assertEqual(self.ana.post('/api/auth/login',json={'username':'ana','password':'Changed.Password.2030'},headers=self.headers).status_code,401)

    def test_mail_ids_cannot_bypass_ownership(self):
        r=self.post(self.ana,{'action':'gf_mail_draft','id':self.la,'mode':'manual','body':'Olá Ana'})
        self.assertEqual(r.status_code,200,r.text)
        mid=r.json()['id']
        for action in ['gf_mail_send','gf_mail_cancel']:
            self.assertEqual(self.post(self.bia,{'action':action,'mail':mid,'confirmed':True}).status_code,403)
        self.assertNotIn(mid,json.dumps(self.state(self.bia)))

    def test_passwords_and_session_tokens_are_not_persisted_in_plaintext(self):
        with closing(sqlite3.connect(main.DB)) as db, db:
            passwords=[r[0] for r in db.execute('SELECT password FROM team_users')]
            tokens=[r[0] for r in db.execute('SELECT token FROM team_sessions')]
            self.assertTrue(all('Password' not in p for p in passwords))
            self.assertNotIn(self.ana.cookies.get('gf_session'),tokens)
        response=self.ana.post('/api/auth/logout',json={},headers=self.headers)
        self.assertEqual(response.status_code,200)
        self.assertEqual(self.ana.get('/api/state',headers=self.headers).status_code,401)

    def test_metrics_sources_do_not_leak_other_portfolios(self):
        store=TeamStore(main.DB)
        store.save_profile(self.la,{'source':'Fonte Ana'})
        store.save_profile(self.lb,{'source':'Fonte Bia'})
        store.event(self.la,'sent','real');store.event(self.lb,'sent','real')
        store.db.close()
        report=self.post(self.ana,{'action':'gf_metrics','start':'2000-01-01','end':'2100-01-01'}).json()
        self.assertEqual(report['counts']['sent'],1)
        self.assertEqual(report['sources'],['Fonte Ana'])

    def test_initial_password_change_is_required_and_manager_is_immutable(self):
        uid=self.add_user('Caio','caio')
        client=TestClient(main.app,base_url='http://127.0.0.1:8780')
        client.post('/api/auth/login',json={'username':'caio','password':'Employee.Password.2030'},headers=self.headers)
        self.assertEqual(client.get('/api/state',headers=self.headers).status_code,403)
        same=client.post('/api/auth/password',json={'current_password':'Employee.Password.2030','password':'Employee.Password.2030'},headers=self.headers)
        self.assertEqual(same.status_code,400)
        self.assertEqual(client.get('/api/state',headers=self.headers).status_code,403)
        manager=self.state(self.manager)['user']
        self.assertEqual(self.post(self.manager,{'action':'team_user_update','user_id':manager['id'],'active':False}).status_code,400)
        client.close()

    def test_login_throttle_and_expired_session(self):
        guest=TestClient(main.app,base_url='http://127.0.0.1:8780')
        for _ in range(8):guest.post('/api/auth/login',json={'username':'does-not-exist','password':'wrong'},headers=self.headers)
        r=guest.post('/api/auth/login',json={'username':'does-not-exist','password':'wrong'},headers=self.headers)
        self.assertIn('tentativas',r.json()['error'])
        with closing(sqlite3.connect(main.DB)) as db, db:db.execute('UPDATE team_sessions SET expires=0')
        self.assertEqual(self.ana.get('/api/state',headers=self.headers).status_code,401)
        guest.close()

    def test_create_assigns_selected_owner_and_seller_cannot_spoof_owner(self):
        r=self.post(self.manager,{'action':'gf_profile','name':'Contato direto Ana','contact':'81999990011','owner_id':self.a})
        self.assertEqual(r.status_code,200,r.text)
        lid=r.json()['id']
        self.assertIn(lid,[l['id'] for l in self.state(self.ana)['leads']])
        r=self.post(self.ana,{'action':'gf_profile','name':'Tentativa','contact':'81999990012','owner_id':self.b})
        self.assertEqual(r.status_code,403)
        self.assertNotIn('Tentativa',[l['name'] for l in self.state(self.manager)['leads']])

    def test_duplicate_error_does_not_reveal_ids_from_another_portfolio(self):
        other=self.post(self.ana,{'action':'gf_profile','name':'Copia','email':'bia@example.test','company':'X','origin':'Outbound','target':'B2B'})
        self.assertEqual(other.status_code,400)
        self.assertNotIn(str(self.lb),other.json()['error'])
        own=self.post(self.ana,{'action':'gf_profile','name':'Copia','email':'ana@example.test','company':'X','origin':'Outbound','target':'B2B'})
        self.assertIn(str(self.la),own.json()['error'])
        manager=self.post(self.manager,{'action':'gf_profile','name':'Copia','email':'bia@example.test','company':'X','origin':'Outbound','target':'B2B'})
        self.assertIn(str(self.lb),manager.json()['error'])

    def test_bulk_distribution_validates_whole_batch_and_replay_is_noop(self):
        self.assertEqual(self.post(self.manager,{'action':'team_assign_many','ids':[self.la,999999],'user_id':self.b}).status_code,400)
        self.assertEqual([l['id'] for l in self.state(self.ana)['leads']],[self.la])
        self.assertEqual(self.post(self.ana,{'action':'team_assign_many','ids':[self.la],'user_id':self.b}).status_code,403)
        result=self.post(self.manager,{'action':'team_assign_many','ids':[self.la,self.lb],'user_id':self.b}).json()
        self.assertEqual(result['changed'],1)
        self.assertEqual(self.state(self.ana)['leads'],[])
        self.assertEqual(self.post(self.manager,{'action':'team_assign_many','ids':[self.la,self.lb],'user_id':self.b}).json()['changed'],0)

    def test_import_assigns_target_and_does_not_reassign_on_repeated_commit(self):
        preview=self.post(self.manager,{'action':'gf_import_preview','csv':'Nome;Empresa;Telefone / contato\nContato importado;Teste;81999990013'}).json()
        self.assertEqual(preview['rows'][0]['row']['contact'],'81999990013')
        result=self.post(self.manager,{'action':'gf_import_commit','batch':preview['batch'],'owner_id':self.a}).json()
        self.assertEqual(result['created'],1)
        lid=result['ids'][0]
        self.assertIn(lid,[l['id'] for l in self.state(self.ana)['leads']])
        self.post(self.manager,{'action':'gf_import_commit','batch':preview['batch'],'owner_id':self.b})
        self.assertIn(lid,[l['id'] for l in self.state(self.ana)['leads']])
        self.assertNotIn(lid,[l['id'] for l in self.state(self.bia)['leads']])

    def test_import_rolls_back_contacts_and_assignments_together(self):
        preview=self.post(self.manager,{'action':'gf_import_preview','csv':'Nome;Telefone\nNovo Um;81999990014\nNovo Dois;81999990015'}).json()
        original=TeamStore.insert_profile
        def fail_second(store,row):
            if row['name']=='Novo Dois': raise ValueError('Falha controlada')
            return original(store,row)
        with patch.object(TeamStore,'insert_profile',fail_second):
            r=self.post(self.manager,{'action':'gf_import_commit','batch':preview['batch'],'owner_id':self.a})
        self.assertEqual(r.status_code,400)
        self.assertNotIn('Novo Um',[l['name'] for l in self.state(self.manager)['leads']])
        result=self.post(self.manager,{'action':'gf_import_commit','batch':preview['batch'],'owner_id':self.a}).json()
        self.assertEqual(result['created'],2)
        self.assertTrue(set(result['ids']).issubset({l['id'] for l in self.state(self.ana)['leads']}))

    def test_whatsapp_events_do_not_move_the_manual_pipeline(self):
        store=TeamStore(main.DB);store.event(self.la,'sent','real');store.event(self.la,'qualified','real');store.db.close()
        self.assertEqual(self.state(self.ana)['team']['stages'][str(self.la)],'new')
        self.post(self.ana,{'action':'team_move','id':self.la,'stage':'qualified'})
        self.post(self.ana,{'action':'gf_outcome','id':self.la,'outcome':'open','reason':'Conversa em andamento'})
        self.assertEqual(self.state(self.ana)['team']['stages'][str(self.la)],'qualified')

    def test_move_to_lost_requires_reason(self):
        def reason():
            with closing(sqlite3.connect(main.DB)) as db:
                return db.execute('SELECT reason FROM gf_profiles WHERE lead_id=?',(self.la,)).fetchone()[0]
        self.assertEqual(self.post(self.ana,{'action':'team_move','id':self.la,'stage':'lost'}).status_code,400)
        self.assertEqual(self.post(self.ana,{'action':'gf_outcome','id':self.la,'outcome':'lost'}).status_code,400)
        self.assertEqual(self.post(self.ana,{'action':'gf_outcome','id':self.la,'outcome':'lost','reason':'  '}).status_code,400)
        self.assertEqual(self.state(self.ana)['team']['stages'][str(self.la)],'new')
        r=self.post(self.ana,{'action':'team_move','id':self.la,'stage':'lost','reason':'Sem orçamento'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(reason(),'Sem orçamento')
        with closing(sqlite3.connect(main.DB)) as db:
            detail=db.execute("SELECT detail FROM team_audit WHERE action='team_move' AND lead_id=? ORDER BY id DESC",(self.la,)).fetchone()[0]
        self.assertEqual(json.loads(detail)['reason'],'Sem orçamento')
        # Reabrir sem motivo não apaga o motivo anterior.
        self.assertEqual(self.post(self.ana,{'action':'gf_outcome','id':self.la,'outcome':'open'}).status_code,200)
        self.assertEqual(reason(),'Sem orçamento')
        # Etapa e motivo juntos: nunca "perdido" com o motivo antigo (ou sem motivo).
        self.assertEqual(self.state(self.ana)['team']['stages'][str(self.la)],'contacted')
        with patch.object(TeamStore,'save_profile',side_effect=ValueError('falha')):
            self.post(self.ana,{'action':'gf_outcome','id':self.la,'outcome':'lost','reason':'Fechou com outro'})
        pair=(self.state(self.ana)['team']['stages'][str(self.la)],reason())
        self.assertIn(pair,[('contacted','Sem orçamento'),('lost','Fechou com outro')])

    def test_contacted_sets_followup_in_three_days_when_missing(self):
        from datetime import datetime, timedelta
        from backend.core import now
        def followup(lid):
            with closing(sqlite3.connect(main.DB)) as db:
                return db.execute('SELECT followup FROM leads WHERE id=?',(lid,)).fetchone()[0]
        self.assertEqual(self.post(self.ana,{'action':'team_move','id':self.la,'stage':'contacted'}).status_code,200)
        delta=datetime.fromisoformat(followup(self.la))-now()
        self.assertTrue(timedelta(days=3)-timedelta(minutes=5)<=delta<=timedelta(days=3),delta)
        # Retorno já definido não é trocado.
        store=TeamStore(main.DB);store.update(self.lb,followup='2099-01-01T09:00:00');store.db.close()
        self.post(self.bia,{'action':'team_move','id':self.lb,'stage':'contacted'})
        self.assertEqual(followup(self.lb),'2099-01-01T09:00:00')

    def test_legacy_stage_is_preserved_once_on_migration(self):
        store=TeamStore(main.DB)
        store.event(self.la,'sent','real')
        with store.db:
            store.db.execute("DELETE FROM team_migrations WHERE name='manual_pipeline_1_5'")
            store.db.execute('DELETE FROM team_stages WHERE lead_id=?',(self.la,))
        store.db.close()
        self.assertEqual(self.state(self.ana)['team']['stages'][str(self.la)],'contacted')
        store=TeamStore(main.DB);store.event(self.la,'qualified','real');store.db.close()
        self.assertEqual(self.state(self.ana)['team']['stages'][str(self.la)],'contacted')

    def test_manual_qualification_counts_once_and_stays_scoped(self):
        for lid,client in [(self.la,self.ana),(self.lb,self.bia)]:
            self.post(client,{'action':'team_move','id':lid,'stage':'qualified'})
            self.post(client,{'action':'team_move','id':lid,'stage':'qualified'})
        report=self.post(self.ana,{'action':'gf_metrics','start':'2000-01-01','end':'2100-01-01'}).json()
        self.assertEqual(report['counts']['qualified'],1)
        self.assertEqual(report['approached'],0)
        self.assertEqual(self.state(self.ana)['meetings'],[])

    def test_seller_can_book_and_cancel_only_owned_lead_with_permission(self):
        store=TeamStore(main.DB);slot=store.slots(store.config(),self.la)[0];store.db.close()
        self.assertEqual(self.post(self.bia,{'action':'gf_book','id':self.la,'start':slot}).status_code,403)
        r=self.post(self.ana,{'action':'gf_book','id':self.la,'start':slot})
        self.assertEqual(r.status_code,200,r.text)
        meeting=next(m for m in self.state(self.ana)['meetings'] if m['lead_id']==self.la)
        self.assertEqual(self.state(self.bia)['meetings'],[])
        self.assertEqual(self.post(self.bia,{'action':'cancel','id':self.la,'meeting':meeting['id']}).status_code,403)
        self.assertEqual(self.post(self.ana,{'action':'cancel','id':self.la,'meeting':meeting['id']}).status_code,200)
        self.post(self.manager,{'action':'team_user_update','user_id':self.a,'permissions':[],'active':True})
        self.ana.post('/api/auth/login',json={'username':'ana','password':'Changed.Password.2030'},headers=self.headers)
        self.assertEqual(self.post(self.ana,{'action':'gf_book','id':self.la,'start':slot}).status_code,403)

    def test_only_manager_can_configure_application_google_credentials(self):
        for action in ('gf_google_config',):
            self.assertEqual(self.post(self.ana,{'action':action,'kind':'google'}).status_code,403)

    def test_seller_sees_only_google_availability_flag(self):
        with patch.dict(main.RUNTIME.values,{'GF_GOOGLE_CLIENT_ID':'PUBLIC_ID','GF_GOOGLE_CLIENT_SECRET':'PRIVATE_SECRET','GF_GOOGLE_REFRESH_TOKEN':'PRIVATE_REFRESH'},clear=True):
            result=self.state(self.ana)
            self.assertEqual(result['commercial']['connections']['configured'],{'google':False})
            self.assertEqual(result['commercial']['connections']['values'],{})
            self.assertNotIn('PRIVATE_SECRET',json.dumps(result))
            self.assertNotIn('PRIVATE_REFRESH',json.dumps(result))

    def test_calendar_visual_actions_enforce_owner_and_save_locally(self):
        store=TeamStore(main.DB);slot=store.slots(store.config(),self.la)[0];store.db.close()
        self.assertEqual(self.post(self.bia,{'action':'gf_calendar_save','id':self.la,'start':slot,'sync':False}).status_code,403)
        self.assertEqual(self.post(self.ana,{'action':'gf_calendar_save','id':self.la,'start':slot,'sync':True}).status_code,400)
        r=self.post(self.ana,{'action':'gf_calendar_save','id':self.la,'start':slot,'sync':False})
        self.assertEqual(r.status_code,200,r.text)
        meeting=next(m for m in self.state(self.ana)['meetings'] if m['lead_id']==self.la)
        r=self.ana.get('/api/calendar',params={'start':slot[:10]+'T00:00:00','end':slot[:10]+'T23:59:59'},headers=self.headers)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['events'][0]['lead_id'],self.la)
        self.assertEqual(self.post(self.ana,{'action':'gf_calendar_cancel','id':self.la,'meeting':meeting['id'],'sync':False}).status_code,200)
        r=self.bia.get('/api/calendar',params={'start':slot[:10]+'T00:00:00','end':slot[:10]+'T23:59:59'},headers=self.headers)
        self.assertEqual(r.json()['events'],[])
        self.assertEqual(self.ana.get('/api/calendar',params={'start':'x','end':'y'},headers=self.headers).status_code,400)

    def lead_rows(self,lid):
        """Linhas que ainda apontam para o contato, em qualquer tabela com coluna lead_id."""
        found={}
        with closing(sqlite3.connect(self.base/'sdr.sqlite3')) as db:
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                columns=[c[1] for c in db.execute(f'PRAGMA table_info("{table}")')]
                if table=='leads': n=db.execute('SELECT COUNT(*) FROM leads WHERE id=?',(lid,)).fetchone()[0]
                elif 'lead_id' in columns: n=db.execute(f'SELECT COUNT(*) FROM "{table}" WHERE lead_id=?',(lid,)).fetchone()[0]
                else: continue
                if n: found[table]=n
        return found

    def test_manager_erases_a_contact_and_everything_linked_to_it(self):
        with closing(sqlite3.connect(self.base/'sdr.sqlite3')) as db:
            db.execute("INSERT INTO messages(lead_id,role,text,created,provider) VALUES (?,?,?,?,?)",(self.la,'user','texto de Cliente Ana','2030-11-01T09:00:00','teste'))
            db.execute("INSERT INTO gf_events(lead_id,kind,mode,acquisition,created) VALUES (?,?,?,?,?)",(self.la,'won','real','','2030-11-01T09:00:00'))
            db.commit()
        before=self.lead_rows(self.la)
        self.assertTrue({'leads','messages','gf_events','gf_profiles','team_assignments'}<=set(before),before)
        response=self.post(self.manager,{'action':'gf_lead_delete','id':self.la,'confirm':True})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.lead_rows(self.la),{})
        self.assertEqual([l['id'] for l in self.state(self.manager)['leads']],[self.lb])
        self.assertTrue(self.lead_rows(self.lb))
        with closing(sqlite3.connect(self.base/'sdr.sqlite3')) as db:
            rows=db.execute("SELECT lead_id,detail FROM team_audit WHERE action='gf_lead_delete'").fetchall()
        self.assertEqual(len(rows),1)
        self.assertIsNone(rows[0][0])
        self.assertEqual(json.loads(rows[0][1]),{'deleted_id':self.la})
        self.assertNotIn('Cliente Ana',json.dumps(rows))

    def test_emergency_stop_of_automation_is_audited(self):
        self.assertEqual(self.post(self.manager,{'action':'gf_automation','enabled':False}).status_code,200)
        with closing(sqlite3.connect(self.base/'sdr.sqlite3')) as db:
            rows=db.execute("SELECT detail FROM team_audit WHERE action='gf_automation'").fetchall()
        self.assertEqual([json.loads(r[0]) for r in rows],[{'enabled':False}])

    def test_unexpected_failure_is_internal_not_external(self):
        with patch.object(main.service,'execute',side_effect=RuntimeError('bug')):
            response=self.post(self.manager,{'action':'gf_knowledge'})
        self.assertEqual(response.status_code,500)
        self.assertNotIn('bug',response.text)
        with patch.object(main.service,'execute',side_effect=OSError('rede')):
            self.assertEqual(self.post(self.manager,{'action':'gf_knowledge'}).status_code,502)

    def test_audit_report_shows_up_to_500_rows(self):
        with closing(sqlite3.connect(self.base/'sdr.sqlite3')) as db:
            db.executemany("INSERT INTO team_audit(actor_id,lead_id,action,detail,created) VALUES (1,NULL,'notes','{}',?)",
                           [('2030-11-01T09:00:00',)]*600)
            db.commit()
        report=self.post(self.manager,{'action':'team_management','start':'2030-11-01','end':'2030-11-01'}).json()
        self.assertEqual(len(report['audit']),500)

    def test_manager_exports_everything_about_one_contact(self):
        """LGPD art. 18: cópia dos dados do titular, só dele, sem o registro interno da equipe."""
        with closing(sqlite3.connect(self.base/'sdr.sqlite3')) as db:
            db.execute("INSERT INTO messages(lead_id,role,text,created,provider) VALUES (?,?,?,?,?)",(self.la,'user','texto de Cliente Ana','2030-11-01T09:00:00','teste'))
            db.execute("INSERT INTO messages(lead_id,role,text,created,provider) VALUES (?,?,?,?,?)",(self.lb,'user','texto de outro','2030-11-01T09:00:00','teste'))
            db.commit()
        self.assertEqual(self.post(self.ana,{'action':'gf_lead_export','id':self.la}).status_code,403)
        self.assertEqual(self.post(self.manager,{'action':'gf_lead_export','id':99999}).status_code,400)
        response=self.post(self.manager,{'action':'gf_lead_export','id':self.la})
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()
        self.assertEqual(data['lead_id'],self.la)
        self.assertEqual(data['tables']['leads'][0]['id'],self.la)
        self.assertIn('texto de Cliente Ana',[m['text'] for m in data['tables']['messages']])
        self.assertEqual({m['lead_id'] for m in data['tables']['messages']},{self.la})
        self.assertNotIn('team_audit',data['tables'])
        self.assertNotIn('texto de outro',response.text)
        with closing(sqlite3.connect(self.base/'sdr.sqlite3')) as db:
            self.assertEqual(db.execute("SELECT lead_id FROM team_audit WHERE action='gf_lead_export'").fetchall(),[(self.la,)])

    def test_luiza_facts_and_notes_reach_the_contact_record_only_in_its_portfolio(self):
        store=TeamStore(self.base/'sdr.sqlite3')
        store.record_info(self.la,'difficulty','Pouca indicação')
        store.message(self.la,'assistant','Luiza (voz): lead frio (1 de 8 informações).','Luiza · qualificação')
        store.message(self.la,'assistant','Rascunho comum','Teste web')
        store.db.close()
        info=self.state(self.ana)['luiza_info'][str(self.la)]
        self.assertEqual([(f['field'],f['value']) for f in info['facts']],[('difficulty','Pouca indicação')])
        self.assertEqual([n['text'] for n in info['notes']],['Luiza (voz): lead frio (1 de 8 informações).'])
        self.assertNotIn(str(self.la),self.state(self.bia)['luiza_info'])

    def test_csv_import_copies_do_not_outlive_the_import_or_the_erasure(self):
        def payloads():
            with closing(sqlite3.connect(self.base/'sdr.sqlite3')) as db:
                return dict(db.execute('SELECT id,payload FROM gf_imports').fetchall())
        done=self.post(self.manager,{'action':'gf_import_preview','csv':'Nome;Telefone\nImportado;81999990013'}).json()['batch']
        self.assertEqual(self.post(self.manager,{'action':'gf_import_commit','batch':done,'owner_id':self.a}).status_code,200)
        self.assertEqual(payloads()[done],'[]')
        # Prévia não concluída que repete o e-mail de Cliente Ana, junto com outra pessoa.
        pending=self.post(self.manager,{'action':'gf_import_preview','csv':'Nome;Email\nCliente Ana;ana@example.test\nOutra;outra@example.test'}).json()['batch']
        self.assertIn('ana@example.test',payloads()[pending])
        exported=self.post(self.manager,{'action':'gf_lead_export','id':self.la}).json()
        self.assertEqual([i['row']['email'] for i in exported['tables']['gf_imports']],['ana@example.test'])
        self.assertEqual(self.post(self.manager,{'action':'gf_lead_delete','id':self.la,'confirm':True}).status_code,200)
        self.assertNotIn('ana@example.test',payloads()[pending])
        self.assertIn('outra@example.test',payloads()[pending])

    def test_erasing_a_contact_needs_the_manager_a_confirmation_and_a_real_contact(self):
        self.assertEqual(self.post(self.ana,{'action':'gf_lead_delete','id':self.la,'confirm':True}).status_code,403)
        self.assertEqual(self.post(self.manager,{'action':'gf_lead_delete','id':self.la}).status_code,400)
        self.assertEqual(self.post(self.manager,{'action':'gf_lead_delete','id':99999,'confirm':True}).status_code,400)
        self.assertTrue(self.lead_rows(self.la))


class WhatsAppConnectorSetupTests(unittest.TestCase):
    def test_missing_connector_explains_node_version_and_npm_ci(self):
        with tempfile.TemporaryDirectory() as temp:
            bridge=whatsapp.Bridge(temp,temp,Path(temp)/'sdr.sqlite3')
            with patch('backend.whatsapp.shutil.which',return_value='/usr/bin/node'):
                with self.assertRaisesRegex(ValueError,r'Node\.js 22\.12.*npm ci'):
                    bridge.start()

    def test_node_connector_does_not_inherit_secret_keys(self):
        import io
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp)/'whatsapp_bridge/node_modules/whatsapp-web.js').mkdir(parents=True)
            bridge=whatsapp.Bridge(temp,temp,Path(temp)/'sdr.sqlite3')
            fake=type('P',(),{'poll':lambda self:None,'stdout':io.StringIO('')})()
            secrets={'GF_SECURITY_MFA_KEY':'m','GF_VOICE_OPENAI_API_KEY':'o','OPENAI_API_KEY':'o','GF_DB_KEY_FILE':'k'}
            with patch.dict('os.environ',{**secrets,'PATH':'/usr/bin','HOME':temp}), \
                 patch('backend.whatsapp.shutil.which',return_value='/usr/bin/node'), \
                 patch('backend.whatsapp.subprocess.Popen',return_value=fake) as popen:
                bridge.start()
            env=popen.call_args.kwargs['env']
            self.assertFalse(set(secrets)&set(env))
            self.assertEqual((env['PATH'],env['GF_WA_SESSION_DIR']),('/usr/bin',str(Path(temp)/'whatsapp_sessions')))

    def test_message_uses_the_company_name_from_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            store=TeamStore(Path(temp)/'sdr.sqlite3')
            whatsapp.schema(store)
            store.save_config({**store.config(),'company':'Empresa Configurada'})
            lid=store.create('Ana','Cliente','81999990013')
            for kind in ('confirmation','scheduling'):
                _,text=whatsapp.render(store,'c1',kind,lid)
                self.assertIn('Empresa Configurada',text)
                self.assertNotIn('Grupo França',text)
            store.db.close()

if __name__=='__main__': unittest.main()


class LoginLockTests(unittest.TestCase):
    """Bloqueio de login: por conta+IP, não pela conta inteira (senão qualquer um trava o gerente)."""
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=TeamStore(Path(self.temp.name)/'x.sqlite3')
        self.store.setup('Manager.Password.2030')

    def tearDown(self):
        self.store.db.close();self.temp.cleanup()

    def test_attacker_ip_cannot_lock_the_manager_out_from_another_ip(self):
        for _ in range(8):
            with self.assertRaises(AccessError): self.store.login('admin','errada','10.0.0.66')
        with self.assertRaises(Throttled): self.store.login('admin','Manager.Password.2030','10.0.0.66')
        self.assertTrue(self.store.login('admin','Manager.Password.2030','10.0.0.5'))

    def test_one_ip_trying_many_accounts_is_still_throttled(self):
        for i in range(30):
            with self.assertRaises(AccessError): self.store.login(f'user{i}','errada','10.0.0.66')
        with self.assertRaises(Throttled): self.store.login('outro','errada','10.0.0.66')

    def test_http_login_lock_answers_429_with_retry_after(self):
        from fastapi.testclient import TestClient
        with patch.object(main,'DB',Path(self.temp.name)/'x.sqlite3'), TestClient(main.app,base_url='http://127.0.0.1:8780') as client:
            headers={'X-SDR-Token':client.get('/api/session').json()['token']}
            for _ in range(8): client.post('/api/auth/login',json={'username':'admin','password':'errada'},headers=headers)
            blocked=client.post('/api/auth/login',json={'username':'admin','password':'errada'},headers=headers)
        self.assertEqual(blocked.status_code,429)
        self.assertEqual(blocked.headers['retry-after'],'900')


class RetentionTests(unittest.TestCase):
    def test_prune_removes_only_expired_attempts_and_old_agent_audit(self):
        with tempfile.TemporaryDirectory() as folder:
            store=TeamStore(Path(folder)/'x.sqlite3')
            try:
                now=time.time()
                with store.db:
                    store.db.executemany('INSERT INTO team_auth_attempts VALUES (?,?,?)',[(f'old{i}',1,now-10) for i in range(10000)])
                    store.db.execute('INSERT INTO team_auth_attempts VALUES (?,?,?)',('live',3,now+600))
                    store.db.executemany("INSERT INTO gf_agent_audit(agent,action,detail,result,created) VALUES ('a','ler','{}','negado',?)",[('2020-01-01T00:00:00',)]*5000)
                    store.db.execute("INSERT INTO gf_agent_audit(agent,action,detail,result,created) VALUES ('a','ler','{}','ok','2099-01-01T00:00:00')")
                store.prune_logs()
                self.assertEqual([r[0] for r in store.db.execute('SELECT key FROM team_auth_attempts')],['live'])
                self.assertEqual(store.db.execute('SELECT count(*) FROM gf_agent_audit').fetchone()[0],1)
            finally: store.db.close()


class StageLabelTests(unittest.TestCase):
    def test_funnel_labels_describe_what_the_lead_did(self):
        # Decisão do dono (17/12/2026): etapa nomeada pela ação comprovada do lead.
        from backend.team import STAGES
        self.assertEqual(STAGES['qualified'], 'Em conversa')
        self.assertEqual(STAGES['meeting'], 'Demonstração')
        self.assertEqual(list(STAGES), ['new','contacted','qualified','meeting','proposal','won','lost'])
