"""Nota confidencial com criptografia de ponta a ponta.

O navegador cifra (AES-256-GCM, chave derivada da frase secreta por PBKDF2) e manda só o resultado.
Aqui só se guarda e devolve base64 opaco: o servidor, o banco, os backups e a IA não leem a nota.
O cofre guarda o sal da frase e um texto-teste cifrado, para o navegador saber se a frase está certa.
Perder a frase perde as notas; `gf_secret_reset` (gerente) apaga tudo para recomeçar.
"""
import base64
import binascii
import time

MAX_NOTE_BYTES = 64 * 1024


def _ensure(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS secret_vault (id INTEGER PRIMARY KEY CHECK (id=1), salt TEXT NOT NULL,
          check_ct TEXT NOT NULL, created_by INTEGER NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS secret_notes (lead_id INTEGER PRIMARY KEY, ct TEXT NOT NULL,
          updated REAL NOT NULL, updated_by INTEGER NOT NULL);''')


def _sealed(value, minimum, maximum):
    """Aceita só base64 do tamanho de um texto cifrado (IV de 12 bytes + tag de 16)."""
    if not isinstance(value, str):
        raise ValueError('Conteúdo cifrado inválido.')
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError('Conteúdo cifrado inválido.') from None
    if not minimum <= len(raw) <= maximum:
        raise ValueError('Conteúdo cifrado inválido.')
    return value


def state(db, ids):
    _ensure(db)
    vault = db.execute('SELECT salt,check_ct FROM secret_vault WHERE id=1').fetchone()
    notes = {str(r['lead_id']): r['ct'] for r in db.execute('SELECT lead_id,ct FROM secret_notes') if r['lead_id'] in ids}
    return {'secret_vault': {'salt': vault['salt'], 'check': vault['check_ct']} if vault else None,
            'secret_notes': notes}


def act(store, user, data):
    """Quem chega aqui já passou por authorize(): setup/reset só gerente; nota exige acesso ao contato."""
    db, kind = store.db, data.get('action')
    _ensure(db)
    if kind == 'gf_secret_setup':
        salt, check = _sealed(data.get('salt'), 16, 16), _sealed(data.get('check'), 29, 512)
        if db.execute('SELECT 1 FROM secret_vault').fetchone():
            raise ValueError('A frase secreta já foi criada.')
        with db:
            db.execute('INSERT INTO secret_vault VALUES (1,?,?,?,?)', (salt, check, user['id'], time.time()))
        store.audit(user, kind)
        return {'ok': True}
    if kind == 'gf_secret_reset':
        if data.get('confirm') is not True:
            raise ValueError('Confirme para apagar todas as notas confidenciais.')
        with db:
            db.execute('DELETE FROM secret_notes')
            db.execute('DELETE FROM secret_vault')
        store.audit(user, kind)
        return {'ok': True}
    lid = int(data.get('id') or 0)
    store.require_lead(user, lid)
    if not db.execute('SELECT 1 FROM secret_vault').fetchone():
        raise ValueError('O gerente ainda não criou a frase secreta.')
    ct = data.get('ct')
    with db:
        if ct == '':
            db.execute('DELETE FROM secret_notes WHERE lead_id=?', (lid,))
        else:
            db.execute('''INSERT INTO secret_notes VALUES (?,?,?,?) ON CONFLICT(lead_id)
                DO UPDATE SET ct=excluded.ct, updated=excluded.updated, updated_by=excluded.updated_by''',
                       (lid, _sealed(ct, 29, MAX_NOTE_BYTES), time.time(), user['id']))
    store.audit(user, kind, lid)
    return {'ok': True}
