"""TOTP second factor. Encryption key is supplied by the process environment."""
import base64
import hashlib
import hmac
import os
import secrets
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pyotp

CHALLENGE_SECONDS = 300
MAX_ATTEMPTS = 5
# Por usuário, somando desafios: cada login novo dava 5 tentativas zeradas.
USER_FAILURES = 10
USER_LOCK_SECONDS = 900


def key():
    value = os.getenv('GF_SECURITY_MFA_KEY', '')
    if not value:
        return None
    try:
        raw = base64.b64decode(value, altchars=b'-_', validate=True)
    except (ValueError, base64.binascii.Error):
        raw = b''
    if len(raw) != 32:
        raise RuntimeError('A chave de MFA configurada é inválida; autenticação suspensa.')
    return raw


def enabled():
    return key() is not None


# Fail-closed (decisão do dono): sem a chave carregada, nenhuma conta entra.
# Só o bootstrap dos testes desliga (backend/tests/conftest.py e "ferramentas.py testes").
REQUIRED = True
BLOCKED = 'Entrada suspensa: a chave de MFA do servidor não foi carregada (GF_SECURITY_MFA_KEY ou private/mfa.key). Avise o administrador.'


def blocked():
    return REQUIRED and not enabled()


def seal(user_id, secret):
    raw = key()
    if raw is None:
        raise RuntimeError('MFA não configurado no servidor.')
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(raw).encrypt(nonce, secret.encode(), str(user_id).encode())


def open_secret(user_id, blob):
    raw = key()
    if raw is None:
        raise RuntimeError('MFA não configurado no servidor.')
    return AESGCM(raw).decrypt(blob[:12], blob[12:], str(user_id).encode()).decode()


def rotate(db, old_raw, new_raw):
    """Recifra os segredos TOTP com a chave nova numa transação; desafios pendentes caem (o usuário entra de novo)."""
    rows = db.execute('SELECT user_id,secret FROM team_mfa').fetchall()
    sealed = []
    for uid, blob in ((r[0], r[1]) for r in rows):
        plain = AESGCM(old_raw).decrypt(blob[:12], blob[12:], str(uid).encode())
        nonce = secrets.token_bytes(12)
        sealed.append((nonce + AESGCM(new_raw).encrypt(nonce, plain, str(uid).encode()), uid))
    with db:
        db.executemany('UPDATE team_mfa SET secret=? WHERE user_id=?', sealed)
        db.execute('DELETE FROM team_mfa_challenges')
    return len(sealed)


def challenge(store, user_id):
    if not enabled():
        return None
    row = store.db.execute('SELECT username FROM team_users WHERE id=? AND active=1', (user_id,)).fetchone()
    if not row:
        return None
    token = secrets.token_urlsafe(32)
    hashed = hashlib.sha256(token.encode()).hexdigest()
    with store.db:
        store.db.execute('DELETE FROM team_mfa_challenges WHERE expires<? OR user_id=?', (time.time(),user_id))
        store.db.execute('INSERT INTO team_mfa_challenges(token,user_id,expires) VALUES (?,?,?)',
                         (hashed,user_id,time.time()+CHALLENGE_SECONDS))
    setup = not store.db.execute('SELECT 1 FROM team_mfa WHERE user_id=? AND enabled=1',(user_id,)).fetchone()
    return token, setup


def pending(store, token):
    hashed = hashlib.sha256(str(token or '').encode()).hexdigest()
    row = store.db.execute('SELECT * FROM team_mfa_challenges WHERE token=? AND expires>? AND attempts<?',
                           (hashed,time.time(),MAX_ATTEMPTS)).fetchone()
    if not row:
        raise ValueError('Desafio de autenticação expirado. Entre novamente.')
    return row


def begin_enrollment(store, token):
    row = pending(store, token)
    user = store.db.execute('SELECT username FROM team_users WHERE id=?', (row['user_id'],)).fetchone()
    if store.db.execute('SELECT 1 FROM team_mfa WHERE user_id=? AND enabled=1',(row['user_id'],)).fetchone():
        raise ValueError('O autenticador já está configurado.')
    secret = pyotp.random_base32()
    with store.db:
        store.db.execute('UPDATE team_mfa_challenges SET pending_secret=? WHERE token=?',
                         (seal(row['user_id'],secret),row['token']))
    uri=pyotp.TOTP(secret).provisioning_uri(name=user['username'],issuer_name='Grupo Franca SDR')
    return {'secret':secret,'uri':uri,'qr':_qr(uri)}


def _qr(text):
    """QR em SVG (sem imagem externa): o celular lê a chave em vez de digitar 32 letras."""
    import io
    import qrcode
    import qrcode.image.svg
    out = io.BytesIO()
    qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2).save(out)
    return 'data:image/svg+xml;base64,' + base64.b64encode(out.getvalue()).decode()


def _totp_step(secret, code, last_step=-1):
    if not isinstance(code,str) or len(code)!=6 or not code.isascii() or not code.isdecimal():
        return None
    totp=pyotp.TOTP(secret)
    current=int(time.time()//30)
    for step in (current-1,current,current+1):
        if step > last_step and hmac.compare_digest(totp.at(step*30),code):
            return step
    return None


def _recovery_hash(user_id, code):
    return hashlib.sha256((str(user_id)+':'+code).encode()).hexdigest()


def _failure_key(uid):
    return 'mfa:'+str(uid)


def _user_blocked(store, uid):
    row = store.db.execute('SELECT count,until FROM team_auth_attempts WHERE key=?',(_failure_key(uid),)).fetchone()
    return bool(row and row['count'] >= USER_FAILURES and row['until'] > time.time())


def _count_failure(store, uid):
    with store.db:
        store.db.execute('''INSERT INTO team_auth_attempts VALUES (?,1,?) ON CONFLICT(key) DO UPDATE
            SET count=CASE WHEN until<? THEN 1 ELSE count+1 END, until=excluded.until''',
            (_failure_key(uid),time.time()+USER_LOCK_SECONDS,time.time()))


def complete(store, token, code, enrollment=False):
    row = pending(store, token)
    uid = row['user_id']
    if _user_blocked(store, uid):
        raise ValueError('Muitas tentativas de código. Aguarde 15 minutos.')
    mfa = store.db.execute('SELECT * FROM team_mfa WHERE user_id=? AND enabled=1',(uid,)).fetchone()
    if enrollment:
        if mfa or not row['pending_secret']:
            raise ValueError('Inicie a configuração do autenticador novamente.')
        secret = open_secret(uid,row['pending_secret'])
        step = _totp_step(secret,code)
    else:
        if not mfa:
            raise ValueError('Configure o autenticador antes de entrar.')
        secret = open_secret(uid,mfa['secret'])
        step = _totp_step(secret,code,mfa['last_step'])
    recovery = None
    if not enrollment and step is None and isinstance(code,str) and 12 <= len(code) <= 64:
        recovery = _recovery_hash(uid,code)
        if not store.db.execute('SELECT 1 FROM team_mfa_recovery WHERE user_id=? AND code_hash=?',
                                (uid,recovery)).fetchone():
            recovery = None
    if step is None and recovery is None:
        with store.db:
            store.db.execute('UPDATE team_mfa_challenges SET attempts=attempts+1 WHERE token=?',(row['token'],))
        _count_failure(store, uid)
        raise ValueError('Código inválido ou já utilizado.')
    codes=[]
    with store.db:
        if enrollment:
            store.db.execute('INSERT INTO team_mfa(user_id,secret,last_step) VALUES (?,?,?)',
                             (uid,seal(uid,secret),step))
            codes=[secrets.token_urlsafe(15) for _ in range(8)]
            store.db.executemany('INSERT INTO team_mfa_recovery(user_id,code_hash) VALUES (?,?)',
                                 [(uid,_recovery_hash(uid,c)) for c in codes])
        elif recovery:
            consumed=store.db.execute('DELETE FROM team_mfa_recovery WHERE user_id=? AND code_hash=?',(uid,recovery))
            if consumed.rowcount!=1:
                raise ValueError('Código inválido ou já utilizado.')
        else:
            advanced=store.db.execute('UPDATE team_mfa SET last_step=? WHERE user_id=? AND last_step<?',
                                      (step,uid,step))
            if advanced.rowcount!=1:
                raise ValueError('Código inválido ou já utilizado.')
        store.db.execute('DELETE FROM team_mfa_challenges WHERE token=?',(row['token'],))
        store.db.execute('DELETE FROM team_auth_attempts WHERE key=?',(_failure_key(uid),))
    return uid,codes,'recovery' if recovery else 'totp'


def reset(store, uid, password, code):
    from .team import verify_password
    row = store.db.execute('SELECT password FROM team_users WHERE id=? AND active=1', (uid,)).fetchone()
    mfa = store.db.execute('SELECT * FROM team_mfa WHERE user_id=? AND enabled=1',(uid,)).fetchone()
    # Mesma trava do login por código: sem ela, quem tem a senha chutaria códigos à vontade.
    if _user_blocked(store, uid):
        raise ValueError('Muitas tentativas de código. Aguarde 15 minutos.')
    if not row or not mfa or not verify_password(password,row['password']):
        _count_failure(store, uid)
        raise ValueError('Reautenticação inválida.')
    step = _totp_step(open_secret(uid,mfa['secret']),code,mfa['last_step'])
    recovery = _recovery_hash(uid,code) if step is None and isinstance(code,str) and 12 <= len(code) <= 64 else None
    if step is None and (not recovery or not store.db.execute(
            'SELECT 1 FROM team_mfa_recovery WHERE user_id=? AND code_hash=?',(uid,recovery)).fetchone()):
        _count_failure(store, uid)
        raise ValueError('Código inválido ou já utilizado.')
    with store.db:
        if recovery:
            used=store.db.execute('DELETE FROM team_mfa_recovery WHERE user_id=? AND code_hash=?',(uid,recovery))
            if used.rowcount!=1: raise ValueError('Código inválido ou já utilizado.')
        else:
            advanced=store.db.execute('UPDATE team_mfa SET last_step=? WHERE user_id=? AND last_step<?',
                                      (step,uid,step))
            if advanced.rowcount!=1: raise ValueError('Código inválido ou já utilizado.')
        store.db.execute('DELETE FROM team_mfa_recovery WHERE user_id=?',(uid,))
        store.db.execute('DELETE FROM team_mfa WHERE user_id=?',(uid,))
        store.db.execute('DELETE FROM team_sessions WHERE user_id=?',(uid,))
    return challenge(store,uid)
