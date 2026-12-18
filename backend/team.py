"""Single-manager accounts, scoped portfolios, commercial stages and actor audit."""
import hashlib
import hmac
import json
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import timedelta

try:
    from argon2 import PasswordHasher, Type
    from argon2.exceptions import VerificationError, InvalidHashError
except ImportError:  # Retain the existing memory-hard format on minimal offline installs.
    PasswordHasher = None
else:
    ARGON2 = PasswordHasher(time_cost=2, memory_cost=32768, parallelism=1,
                            hash_len=32, salt_len=16, type=Type.ID)

from .commercial import GrowthStore, identity
from .core import norm
from . import agents
from .core import stamp, now
from . import mfa, secret_notes

PERMISSIONS = {
    'create': 'Cadastrar contatos', 'edit': 'Editar contatos',
    'move': 'Mover oportunidades', 'message': 'Enviar mensagens de WhatsApp',
    'book': 'Agendar reuniões', 'import': 'Importar contatos',
    'cadence': 'Executar cadências',
    'voice': 'Selecionar e acompanhar ligações de voz',
}
DEFAULT_PERMISSIONS = ['create', 'edit', 'move', 'message', 'book']
SESSION_IDLE_SECONDS = 30 * 60
STAGES = {
    'new': 'Novos', 'contacted': 'Contatados', 'qualified': 'Em conversa',
    'meeting': 'Demonstração', 'proposal': 'Proposta', 'won': 'Ganho', 'lost': 'Perdido',
}


class AccessError(Exception):
    pass


class Throttled(AccessError):
    """Muitas tentativas: a rota responde 429 com Retry-After."""


class Saturated(AccessError):
    """Servidor ocupado calculando senhas: a rota responde 503 com Retry-After."""


# Cada hash usa 32 MiB (Argon2id) ou 32 MiB (scrypt): sem teto, logins simultâneos esgotam a memória.
HASHING_SLOTS = 4
HASHING = threading.BoundedSemaphore(HASHING_SLOTS)
HASH_WAIT = 5


@contextmanager
def _hash_slot():
    if not HASHING.acquire(timeout=HASH_WAIT):
        raise Saturated('Muitas entradas ao mesmo tempo. Tente de novo em instantes.')
    try:
        yield
    finally:
        HASHING.release()


def _encode(password, salt):
    if PasswordHasher is not None and salt is None:
        return ARGON2.hash(password)
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=32768, r=8, p=3, maxmem=64*1024*1024).hex()
    return salt + ':' + digest


_DUMMY = []


def _dummy_hash():
    if not _DUMMY:
        _DUMMY.append(password_hash(secrets.token_urlsafe(24)))
    return _DUMMY[0]


def password_hash(password, salt=None):
    if not isinstance(password, str) or not 10 <= len(password) <= 128:
        raise ValueError('A senha deve ter de 10 a 128 caracteres.')
    with _hash_slot():
        return _encode(password, salt)


def verify_password(password, encoded):
    if not isinstance(password, str) or not isinstance(encoded, str):
        return False
    if encoded.startswith('$argon2id$'):
        if PasswordHasher is None:
            return False
        with _hash_slot():
            try:
                return ARGON2.verify(encoded, password)
            except (VerificationError, InvalidHashError):
                return False
    if not 10 <= len(password) <= 128:
        return False
    try:
        with _hash_slot():
            return hmac.compare_digest(_encode(password, encoded.split(':')[0]), encoded)
    except (ValueError, TypeError, AttributeError):
        return False


class TeamStore(GrowthStore):
    def __init__(self, path):
        super().__init__(path)
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS team_users (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL UNIQUE,
          password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('manager','seller')),
          active INTEGER NOT NULL DEFAULT 1, permissions TEXT NOT NULL,
          target INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0,
          created TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS team_single_manager ON team_users(role) WHERE role='manager';
        CREATE TABLE IF NOT EXISTS team_sessions (
          token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES team_users(id),
          expires REAL NOT NULL, idle_expires REAL NOT NULL DEFAULT 0,
          last_seen REAL NOT NULL DEFAULT 0, mfa_verified INTEGER NOT NULL DEFAULT 0,
          created REAL NOT NULL DEFAULT 0, device TEXT NOT NULL DEFAULT 'Desconhecido');
        CREATE TABLE IF NOT EXISTS team_assignments (
          lead_id INTEGER PRIMARY KEY REFERENCES leads(id), user_id INTEGER NOT NULL REFERENCES team_users(id));
        CREATE TABLE IF NOT EXISTS team_stages (
          lead_id INTEGER PRIMARY KEY REFERENCES leads(id), stage TEXT NOT NULL,
          updated TEXT NOT NULL, actor_id INTEGER NOT NULL REFERENCES team_users(id));
        CREATE TABLE IF NOT EXISTS team_audit (
          id INTEGER PRIMARY KEY, actor_id INTEGER NOT NULL REFERENCES team_users(id),
          lead_id INTEGER REFERENCES leads(id), action TEXT NOT NULL,
          detail TEXT NOT NULL DEFAULT '{}', created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS team_audit_date ON team_audit(created,actor_id);
        CREATE INDEX IF NOT EXISTS team_audit_lead ON team_audit(lead_id,action);
        CREATE INDEX IF NOT EXISTS team_assignments_user ON team_assignments(user_id);
        CREATE TABLE IF NOT EXISTS team_imports (
          batch TEXT PRIMARY KEY REFERENCES gf_imports(id), user_id INTEGER NOT NULL REFERENCES team_users(id));
        CREATE TABLE IF NOT EXISTS team_auth_attempts (key TEXT PRIMARY KEY, count INTEGER NOT NULL, until REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS team_mfa (
          user_id INTEGER PRIMARY KEY REFERENCES team_users(id), secret BLOB NOT NULL,
          last_step INTEGER NOT NULL DEFAULT -1, enabled INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS team_mfa_challenges (
          token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES team_users(id),
          expires REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
          pending_secret BLOB);
        CREATE TABLE IF NOT EXISTS team_mfa_recovery (
          user_id INTEGER NOT NULL REFERENCES team_users(id), code_hash TEXT NOT NULL,
          PRIMARY KEY(user_id,code_hash));
        ''')
        session_columns = {row[1] for row in self.db.execute('PRAGMA table_info(team_sessions)')}
        if 'idle_expires' not in session_columns:
            # Existing live sessions get at most one fresh idle window, never a longer absolute life.
            with self.db:
                self.db.execute('ALTER TABLE team_sessions ADD COLUMN idle_expires REAL NOT NULL DEFAULT 0')
                self.db.execute('ALTER TABLE team_sessions ADD COLUMN last_seen REAL NOT NULL DEFAULT 0')
                current = time.time()
                self.db.execute('UPDATE team_sessions SET idle_expires=MIN(expires,?),last_seen=?',
                                (current + SESSION_IDLE_SECONDS, current))
        if 'mfa_verified' not in session_columns:
            with self.db:
                self.db.execute('ALTER TABLE team_sessions ADD COLUMN mfa_verified INTEGER NOT NULL DEFAULT 0')
        if 'created' not in session_columns:
            with self.db:
                self.db.execute('ALTER TABLE team_sessions ADD COLUMN created REAL NOT NULL DEFAULT 0')
                self.db.execute('UPDATE team_sessions SET created=MAX(0,expires-43200)')
        if 'device' not in session_columns:
            with self.db:
                self.db.execute("ALTER TABLE team_sessions ADD COLUMN device TEXT NOT NULL DEFAULT 'Desconhecido'")
        manager = self.db.execute("SELECT id FROM team_users WHERE role='manager'").fetchone()
        self.db.execute('CREATE TABLE IF NOT EXISTS team_migrations (name TEXT PRIMARY KEY)')
        # Só grava se houver contato sem carteira ou migração pendente: abrir o store não toma a trava de escrita.
        if manager and self.db.execute('''SELECT 1 WHERE EXISTS (SELECT 1 FROM leads l WHERE NOT EXISTS (SELECT 1 FROM team_assignments a WHERE a.lead_id=l.id))
              OR EXISTS (SELECT 1 FROM leads l WHERE NOT EXISTS (SELECT 1 FROM lead_meta m WHERE m.lead_id=l.id))
              OR NOT EXISTS (SELECT 1 FROM team_migrations WHERE name='manual_pipeline_1_5')''').fetchone():
            with self.db:
                self.db.execute('INSERT OR IGNORE INTO team_assignments SELECT id,? FROM leads', (manager['id'],))
                self.db.execute('INSERT OR IGNORE INTO lead_meta(lead_id,owner) SELECT id,? FROM leads', (self.default_owner(),))
                if not self.db.execute("SELECT 1 FROM team_migrations WHERE name='manual_pipeline_1_5'").fetchone():
                    # Preserve the visible legacy stage once; subsequent changes are manual.
                    for lead in self.leads():
                        if self.db.execute('SELECT 1 FROM team_stages WHERE lead_id=?',(lead['id'],)).fetchone(): continue
                        outcome=self.profile(lead['id'])['outcome']
                        kinds={r[0] for r in self.db.execute("SELECT kind FROM gf_events WHERE lead_id=? AND mode='real'",(lead['id'],))}
                        stage=outcome if outcome in ('won','lost') else 'new'
                        if stage=='new':
                            if 'meeting_booked' in kinds and self.db.execute('SELECT 1 FROM meetings WHERE lead_id=? AND active=1',(lead['id'],)).fetchone(): stage='meeting'
                            elif 'qualified' in kinds: stage='qualified'
                            elif kinds & {'sent','received'}: stage='contacted'
                        self.db.execute('INSERT INTO team_stages VALUES (?,?,?,?)',(lead['id'],stage,stamp(),manager['id']))
                    self.db.execute("INSERT INTO team_migrations VALUES ('manual_pipeline_1_5')")


    def public_user(self, row):
        return {key: (json.loads(row[key]) if key == 'permissions' else row[key])
                for key in ('id','name','username','role','active','permissions','target','must_change','created')}

    def users(self):
        return [self.public_user(r) for r in self.db.execute('SELECT * FROM team_users ORDER BY role,name,id')]

    def current_user(self, token, touch=True):
        hashed = hashlib.sha256(token.encode()).hexdigest()
        current = time.time()
        row = self.db.execute('''SELECT u.*,s.mfa_verified FROM team_sessions s JOIN team_users u ON u.id=s.user_id
            WHERE s.token=? AND s.expires>? AND s.idle_expires>? AND u.active=1''',
            (hashed, current, current)).fetchone()
        if row and (mfa.blocked() or (mfa.enabled() and not row['mfa_verified'])):
            return None
        if row and touch:  # atualização automática da tela não conta como uso
            with self.db:
                self.db.execute('UPDATE team_sessions SET last_seen=?,idle_expires=MIN(expires,?) WHERE token=?',
                                (current, current + SESSION_IDLE_SECONDS, hashed))
        return self.public_user(row) if row else None

    def session(self, uid, mfa_verified=False, user_agent=''):
        token = secrets.token_urlsafe(40)
        current = time.time()
        if mfa.blocked():
            raise AccessError(mfa.BLOCKED)
        role = self.db.execute('SELECT role FROM team_users WHERE id=? AND active=1',(uid,)).fetchone()
        if not role or (mfa.enabled() and not mfa_verified):
            raise AccessError('Autenticação adicional obrigatória.')
        agent=str(user_agent).lower()
        device=next((name for marker,name in (('edg/','Edge'),('firefox/','Firefox'),
                 ('chrome/','Chrome'),('safari/','Safari')) if marker in agent),'Outro navegador')
        with self.db:
            self.db.execute('DELETE FROM team_sessions WHERE expires<? OR idle_expires<?', (current,current))
            # Sessão única (decisão do dono): o novo login encerra as anteriores do mesmo usuário.
            self.db.execute('DELETE FROM team_sessions WHERE user_id=?', (uid,))
            self.db.execute('''INSERT INTO team_sessions(token,user_id,expires,idle_expires,last_seen,mfa_verified,created,device)
                VALUES (?,?,?,?,?,?,?,?)''',
                            (hashlib.sha256(token.encode()).hexdigest(), uid, current+12*3600,
                             current+SESSION_IDLE_SECONDS, current, int(mfa_verified),current,device))
        return token

    def sessions_for(self, user, token):
        current_hash=hashlib.sha256(token.encode()).hexdigest()
        return [{'id':row['token'][:24], 'created':row['created'],
                 'last_seen':row['last_seen'], 'expires':min(row['expires'],row['idle_expires']),
                 'device':row['device'], 'current':row['token']==current_hash}
                for row in self.db.execute('''SELECT token,created,last_seen,expires,idle_expires,device
                    FROM team_sessions WHERE user_id=? AND expires>? AND idle_expires>?
                    ORDER BY created DESC''',(user['id'],time.time(),time.time()))]

    def revoke_session(self, user, public_id):
        if not isinstance(public_id,str) or len(public_id)!=24 or any(c not in '0123456789abcdef' for c in public_id):
            raise ValueError('Sessão inválida.')
        with self.db:
            row=self.db.execute('SELECT token FROM team_sessions WHERE user_id=? AND substr(token,1,24)=?',
                                (user['id'],public_id)).fetchone()
            if not row:
                raise ValueError('Sessão não encontrada.')
            self.db.execute('DELETE FROM team_sessions WHERE token=? AND user_id=?',(row['token'],user['id']))
        return True

    def setup(self, password):
        encoded = password_hash(password)
        try:
            self.db.execute('BEGIN IMMEDIATE')
            if self.db.execute('SELECT 1 FROM team_users LIMIT 1').fetchone():
                raise ValueError('O gerente já foi cadastrado. Entre com sua conta.')
            uid = self.db.execute('INSERT INTO team_users(name,username,password,role,permissions,created) VALUES (?,?,?,?,?,?)',
                                  ('Gerente','admin',encoded,'manager',json.dumps(list(PERMISSIONS)),stamp())).lastrowid
            self.db.execute('INSERT OR IGNORE INTO team_assignments SELECT id,? FROM leads', (uid,))
            self.db.execute('INSERT OR IGNORE INTO lead_meta(lead_id,owner) SELECT id,? FROM leads', ('Gerente',))
            # One fixed agent: preserve approved conversation texts, select the own local engine.
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", ('provider',json.dumps('França IA',ensure_ascii=False)))
            self.db.commit()
            return uid
        except Exception:
            self.db.rollback()
            raise

    def prune_logs(self, days=180):
        """Na partida: tentativas de login vencidas e auditoria antiga dos agentes (cresciam sem limite)."""
        limit = (now() - timedelta(days=days)).isoformat(timespec='seconds')
        with self.db:
            self.db.execute('DELETE FROM team_auth_attempts WHERE until<?', (time.time(),))
            self.db.execute('DELETE FROM gf_agent_audit WHERE created<?', (limit,))

    def login(self, username, password, remote):
        if mfa.blocked():
            raise AccessError(mfa.BLOCKED)
        username = str(username).strip().lower()[:100]
        # Trava o par conta+IP (8 erros) e o IP (30 erros, vários usuários). Não trava a conta sozinha:
        # senão qualquer pessoa da rede bloquearia o gerente errando a senha dele.
        limits = {'pair:'+remote+'|'+username: 8, 'ip:'+remote: 30}
        keys = list(limits)
        for key, limit in limits.items():
            row = self.db.execute('SELECT * FROM team_auth_attempts WHERE key=?', (key,)).fetchone()
            if row and row['count'] >= limit and row['until'] > time.time():
                raise Throttled('Muitas tentativas. Aguarde 15 minutos.')
        row = self.db.execute('SELECT * FROM team_users WHERE username=?', (username,)).fetchone()
        # Sempre calcula um hash: responder rápido para usuário inexistente revelaria quem existe.
        valid = verify_password(password, row['password'] if row else _dummy_hash())
        if not row or not row['active'] or not valid:
            with self.db:
                for key in keys:
                    self.db.execute('''INSERT INTO team_auth_attempts VALUES (?,1,?) ON CONFLICT(key) DO UPDATE
                        SET count=CASE WHEN until<? THEN 1 ELSE count+1 END, until=excluded.until''',
                        (key,time.time()+900,time.time()))
            raise AccessError('Usuário ou senha inválidos.')
        with self.db:
            # Só zera o par: entrar na própria conta não pode zerar o contador do IP (tentativas em outras contas).
            self.db.execute('DELETE FROM team_auth_attempts WHERE key=?',(keys[0],))
            if PasswordHasher is not None and (not row['password'].startswith('$argon2id$') or ARGON2.check_needs_rehash(row['password'])):
                self.db.execute('UPDATE team_users SET password=? WHERE id=?',
                                (password_hash(password), row['id']))
        return row['id']

    def require_lead(self, user, lid):
        # Vendedor recebe a mesma resposta para contato inexistente e alheio: não revela o que existe.
        if user['role'] != 'manager' and not self.db.execute('SELECT 1 FROM team_assignments WHERE lead_id=? AND user_id=?', (lid,user['id'])).fetchone():
            raise AccessError('Contato não encontrado na sua carteira.')
        if not self.lead(lid):
            raise ValueError('Contato não encontrado.')

    def visible_ids(self, user):
        if user['role'] == 'manager':
            return {r[0] for r in self.db.execute('SELECT id FROM leads')}
        return {r[0] for r in self.db.execute('SELECT lead_id FROM team_assignments WHERE user_id=?',(user['id'],))}

    def assign(self, lid, uid):
        row = self.db.execute('SELECT * FROM team_users WHERE id=? AND active=1', (uid,)).fetchone()
        if not row or not self.lead(lid):
            raise ValueError('Selecione um contato e um usuário ativo.')
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO team_assignments VALUES (?,?)',(lid,uid))
            self.db.execute('INSERT OR IGNORE INTO lead_meta(lead_id) VALUES (?)',(lid,))
            self.db.execute('UPDATE lead_meta SET owner=? WHERE lead_id=?',(row['name'],lid))

    def insert_profile(self, row):
        lid=super().insert_profile(row)
        uid=getattr(self,'request_owner_id',None)
        if uid is not None:
            owner=self.db.execute('SELECT name FROM team_users WHERE id=? AND active=1',(uid,)).fetchone()
            if not owner: raise ValueError('Responsável indisponível.')
            # Participate in the caller's transaction, including the CSV batch.
            self.db.execute('INSERT INTO team_assignments VALUES (?,?)',(lid,uid))
            self.db.execute('UPDATE lead_meta SET owner=? WHERE lead_id=?',(owner['name'],lid))
        return lid

    def assign_many(self, user, ids, uid):
        if user['role']!='manager': raise AccessError('Somente o gerente pode distribuir contatos.')
        if not isinstance(ids,list) or not 1<=len(ids)<=500 or any(type(lid) is not int or lid<1 for lid in ids):
            raise ValueError('Selecione de 1 a 500 contatos válidos.')
        ids=list(dict.fromkeys(ids))
        owner=self.db.execute('SELECT name FROM team_users WHERE id=? AND active=1',(uid,)).fetchone()
        if not owner or any(not self.lead(lid) for lid in ids): raise ValueError('Confira os contatos e o responsável selecionados.')
        changed=0
        with self.db:
            for lid in ids:
                previous=self.db.execute('SELECT user_id FROM team_assignments WHERE lead_id=?',(lid,)).fetchone()
                if previous and previous[0]==uid: continue
                self.db.execute('INSERT OR REPLACE INTO team_assignments VALUES (?,?)',(lid,uid))
                self.db.execute('INSERT OR IGNORE INTO lead_meta(lead_id) VALUES (?)',(lid,))
                self.db.execute('UPDATE lead_meta SET owner=? WHERE lead_id=?',(owner['name'],lid))
                self.db.execute('INSERT INTO team_audit(actor_id,lead_id,action,detail,created) VALUES (?,?,?,?,?)',
                    (user['id'],lid,'team_assign',json.dumps({'user_id':uid,'batch':True}),stamp()))
                changed+=1
        return {'ok':True,'changed':changed}

    def stage(self, lead):
        saved = self.db.execute('SELECT stage FROM team_stages WHERE lead_id=?',(lead['id'],)).fetchone()
        outcome = self.profile(lead['id'])['outcome']
        if outcome in ('won','lost'): return outcome
        if saved: return saved['stage']
        # Voice qualification is deferred; WhatsApp events do not move cards.
        return 'new'

    def move(self, user, lid, stage, reason=None):
        # reason=None mantém o motivo salvo; texto (mesmo vazio) substitui. "Perdido" exige motivo.
        lead = self.lead(lid)
        if stage not in STAGES: raise ValueError('Etapa inválida.')
        if lead['blocked']: raise ValueError('Contato bloqueado. O pedido de não contato permanece ativo.')
        if reason is not None and not isinstance(reason, str): raise ValueError('O motivo deve ser texto.')
        reason = None if reason is None else reason.strip()
        if reason is not None and len(reason) > 1000: raise ValueError('O motivo aceita até 1000 caracteres.')
        previous = self.stage(lead)
        if stage == 'lost' and len(reason or '') < 3 and previous != 'lost':
            raise ValueError('Informe o motivo da perda (mínimo de 3 caracteres).')
        if stage == previous:
            if reason is not None and (stage != 'lost' or len(reason) >= 3):
                with self.db:
                    self.db.execute('INSERT OR IGNORE INTO gf_profiles(lead_id) VALUES (?)',(lid,))
                    self.db.execute('UPDATE gf_profiles SET reason=? WHERE lead_id=?',(reason,lid))
            return {'ok':True, 'changed':False}
        detail = {'from':previous,'to':stage}
        if reason is not None: detail['reason'] = reason
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO team_stages VALUES (?,?,?,?)',(lid,stage,stamp(),user['id']))
            self.db.execute('INSERT OR IGNORE INTO gf_profiles(lead_id) VALUES (?)',(lid,))
            self.db.execute('UPDATE gf_profiles SET outcome=? WHERE lead_id=?',(stage if stage in ('won','lost') else 'open',lid))
            if reason is not None:
                self.db.execute('UPDATE gf_profiles SET reason=? WHERE lead_id=?',(reason,lid))
            self.db.execute('UPDATE leads SET updated=? WHERE id=?',(stamp(),lid))
            if stage == 'contacted' and not lead['followup']:
                # Regra do dono: 3 dias sem resposta = sem seguimento. O retorno marca esse prazo.
                self.db.execute('UPDATE leads SET followup=? WHERE id=?',((now()+timedelta(days=3)).isoformat(timespec='seconds'),lid))
            self.db.execute('INSERT INTO team_audit(actor_id,lead_id,action,detail,created) VALUES (?,?,?,?,?)',
                            (user['id'],lid,'team_move',json.dumps(detail),stamp()))
            if stage in ('won','qualified'):
                self.db.execute('INSERT INTO gf_events(lead_id,kind,mode,acquisition,created) VALUES (?,?,?,?,?)',
                                (lid,stage,'manual',self.profile(lid)['source'] or lead['origin'],stamp()))
        # Moving a card never creates a meeting or sends a message.
        return {'ok':True,'changed':True}

    # Tabelas ligadas ao contato só por outra chave (chamada, reunião ou e-mail dele).
    LEAD_CHILDREN = (
        ('voice_audit', 'call_id', 'SELECT id FROM voice_calls WHERE lead_id=?'),
        ('voice_calendar_actions', 'call_id', 'SELECT id FROM voice_calls WHERE lead_id=?'),
        ('voice_decisions', 'call_id', 'SELECT id FROM voice_calls WHERE lead_id=?'),
        ('voice_events', 'call_id', 'SELECT id FROM voice_calls WHERE lead_id=?'),
        ('voice_evidence', 'call_id', 'SELECT id FROM voice_calls WHERE lead_id=?'),
        ('voice_offers', 'call_id', 'SELECT id FROM voice_calls WHERE lead_id=?'),
        ('voice_tools', 'call_id', 'SELECT id FROM voice_calls WHERE lead_id=?'),
        ('voice_transcripts', 'call_id', 'SELECT id FROM voice_calls WHERE lead_id=?'),
        ('gf_attempts', 'mail_id', 'SELECT id FROM gf_mail WHERE lead_id=?'),
        ('gf_calendar', 'meeting_id', 'SELECT id FROM meetings WHERE lead_id=?'),
    )

    def import_items(self, lid):
        """Linhas de prévias de CSV (gf_imports.payload) que são deste contato: mesmo telefone/e-mail
        ou, se ele não tem nenhum dos dois, mesmo nome e empresa. {lote: (todas as linhas, as dele)}."""
        lead, info = self.lead(lid), self.profile(lid)
        keys = {identity(lead['contact']), identity(info['email'])} - {''}
        def mine(row):
            if keys:
                return bool(keys & {identity(row.get('contact', '')), identity(row.get('email', ''))})
            return bool(norm(lead['company'])) and (norm(row.get('name', '')), norm(row.get('company', ''))) == (norm(lead['name']), norm(lead['company']))
        found = {}
        for record in self.db.execute("SELECT id,payload FROM gf_imports WHERE payload!='[]'"):
            items = json.loads(record['payload'])
            hits = [item for item in items if isinstance(item.get('row'), dict) and mine(item['row'])]
            if hits:
                found[record['id']] = (items, hits)
        return found

    def delete_lead(self, user, lid, reason=None):
        """Apaga o contato e tudo que aponta para ele (pedido de exclusão da LGPD). Não tem volta.

        Mantém voice_blocks e voice_suspensions: são a lista de quem pediu para não ser chamado
        e precisam sobreviver à exclusão para o pedido continuar valendo. O que sobra de rastro é
        só o ID apagado, no registro de auditoria.
        shortcut: não apaga eventos já criados no Google Agenda nem a conversa do WhatsApp no
        aparelho; isso é feito à mão na conta de cada um, e quem usar a exclusão precisa saber.
        """
        if not self.lead(lid):
            raise ValueError('Contato não encontrado.')
        db = self.db
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        imports = self.import_items(lid)
        with db:
            db.execute('PRAGMA defer_foreign_keys=ON')
            for batch, (items, hits) in imports.items():
                db.execute('UPDATE gf_imports SET payload=? WHERE id=?',
                           (json.dumps([i for i in items if i not in hits], ensure_ascii=False), batch))
            for table, column, subquery in self.LEAD_CHILDREN:
                if table in tables:
                    db.execute(f'DELETE FROM "{table}" WHERE {column} IN ({subquery})', (lid,))  # noqa: S608
            for table in sorted(tables - {'leads'}):
                if any(c[1] == 'lead_id' for c in db.execute(f'PRAGMA table_info("{table}")')):
                    db.execute(f'DELETE FROM "{table}" WHERE lead_id=?', (lid,))  # noqa: S608
            db.execute('DELETE FROM leads WHERE id=?', (lid,))
        self.audit(user, 'gf_lead_delete', None, {'deleted_id': lid, **(reason or {})})
        return {'ok': True}

    EXPORT_SKIP = {'team_audit', 'secret_notes'}  # registro interno da equipe; notas cifradas que só a equipe abre

    def export_lead(self, user, lid):
        """Cópia de tudo que o banco guarda sobre o contato (pedido de acesso da LGPD, art. 18)."""
        if not self.lead(lid):
            raise ValueError('Contato não encontrado.')
        db = self.db
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} - self.EXPORT_SKIP
        found = {'leads': [dict(r) for r in db.execute('SELECT * FROM leads WHERE id=?', (lid,))]}
        for table, column, subquery in self.LEAD_CHILDREN:
            if table in tables:
                found[table] = [dict(r) for r in db.execute(f'SELECT * FROM "{table}" WHERE {column} IN ({subquery})', (lid,))]  # noqa: S608
        for table in sorted(tables - {'leads'}):
            if any(c[1] == 'lead_id' for c in db.execute(f'PRAGMA table_info("{table}")')):
                found[table] = [dict(r) for r in db.execute(f'SELECT * FROM "{table}" WHERE lead_id=?', (lid,))]  # noqa: S608
        imported = [{'import': batch, **item} for batch, (_, hits) in self.import_items(lid).items() for item in hits]
        if imported:
            found['gf_imports'] = imported
        self.audit(user, 'gf_lead_export', lid)
        return {'lead_id': lid, 'exported': stamp(), 'tables': {k: v for k, v in found.items() if v},
                'not_included': 'Eventos no Google Agenda e conversas no WhatsApp do aparelho ficam nessas contas.'}

    def stale_leads(self, months):
        """Contatos sem nenhuma atividade (cadastro, mensagem, ação da equipe, reunião, evento, ligação,
        WhatsApp) há mais de `months` meses. Cliente ganho nunca entra: é cliente ativo, não contato parado."""
        if int(months) < 6:
            raise ValueError('Prazo de retenção mínimo: 6 meses.')
        cutoff = (now() - timedelta(days=round(int(months) * 30.44))).isoformat(timespec='seconds')
        tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        clauses = [f'NOT EXISTS (SELECT 1 FROM {t} WHERE lead_id=l.id AND created >= :c)'  # noqa: S608 - nomes fixos desta lista
                   for t in ('messages', 'team_audit', 'gf_events', 'gf_voice_sessions', 'wa_receipts') if t in tables]
        clauses += ['NOT EXISTS (SELECT 1 FROM meetings WHERE lead_id=l.id AND (active=1 OR start >= :c))',
                    "NOT EXISTS (SELECT 1 FROM gf_profiles WHERE lead_id=l.id AND outcome='won')",
                    "NOT EXISTS (SELECT 1 FROM team_stages WHERE lead_id=l.id AND stage='won')"]
        sql = 'SELECT id FROM leads l WHERE updated < :c AND ' + ' AND '.join(clauses) + ' ORDER BY id'  # noqa: S608
        return [r[0] for r in self.db.execute(sql, {'c': cutoff})]

    def purge_stale(self, months, apply=False):
        """Sem `apply`, só lista. Com `apply`, apaga cada um como no pedido de exclusão (registrado em nome do gerente)."""
        ids = self.stale_leads(months)
        if apply and ids:
            owner = dict(self.db.execute("SELECT id FROM team_users WHERE role='manager' ORDER BY id LIMIT 1").fetchone())
            for lid in ids:
                self.delete_lead(owner, lid, {'motivo': 'retencao', 'meses': int(months)})
        return ids

    def audit(self, user, action, lid=None, detail=None):
        with self.db:
            self.db.execute('INSERT INTO team_audit(actor_id,lead_id,action,detail,created) VALUES (?,?,?,?,?)',
                            (user['id'],lid,action,json.dumps(detail or {},ensure_ascii=False),stamp()))

    def team_state(self, user):
        ids = self.visible_ids(user)
        leads = [l for l in self.leads() if l['id'] in ids]
        assignments = {str(r['lead_id']):r['user_id'] for r in self.db.execute('SELECT * FROM team_assignments') if r['lead_id'] in ids}
        # Mesma regra de stage(), numa consulta só (antes: 2 por contato).
        rows = {r[0]:(r[1],r[2]) for r in self.db.execute('SELECT l.id,p.outcome,s.stage FROM leads l LEFT JOIN gf_profiles p ON p.lead_id=l.id LEFT JOIN team_stages s ON s.lead_id=l.id')}
        def stage(lid):
            outcome, saved = rows.get(lid, (None, None))
            return outcome if outcome in ('won','lost') else saved or 'new'
        return {'stages':{str(l['id']):stage(l['id']) for l in leads},'stage_labels':STAGES,
                'site_response':self.site_response(ids),
                'assignments':assignments,'permission_labels':PERMISSIONS,
                'users':self.users() if user['role']=='manager' else [user]}

    def site_response(self, ids):
        """Contatos do formulário do site: quantos já foram respondidos e o tempo até a 1ª ação no CRM.
        Resposta = primeira mudança de etapa ou envio registrado. Resposta pelo WhatsApp pessoal só conta se o card for movido."""
        from datetime import datetime
        from statistics import median
        rows = [r for r in self.db.execute('''SELECT l.id,l.created,(SELECT min(a.created) FROM team_audit a
            WHERE a.lead_id=l.id AND a.action IN ('team_move','send')) FROM leads l JOIN gf_profiles p ON p.lead_id=l.id
            WHERE p.source='Site (formulário)' ''') if r[0] in ids]
        minutes = [(datetime.fromisoformat(r[2]) - datetime.fromisoformat(r[1])).total_seconds() / 60 for r in rows if r[2]]
        waiting = [r for r in rows if not r[2]]
        late = sum((now() - datetime.fromisoformat(r[1])).total_seconds() > 3600 for r in waiting)
        return {'total':len(rows),'responded':len(minutes),'waiting':len(waiting),'waiting_over_1h':late,
                'median_minutes':round(median(minutes)) if minutes else None}

    def management(self, start, end):
        from datetime import datetime
        try:
            lower = datetime.fromisoformat(str(start)).date().isoformat()
            upper = (datetime.fromisoformat(str(end)).date()+timedelta(days=1)).isoformat()
            if lower >= upper: raise ValueError()
        except (ValueError,TypeError): raise ValueError('Informe um período válido.') from None
        rows=[]
        for user in self.users():
            uid=user['id']
            actions=[dict(r) for r in self.db.execute('SELECT * FROM team_audit WHERE actor_id=? AND created>=? AND created<? ORDER BY id',(uid,lower,upper))]
            carteira=[self.lead(r[0]) for r in self.db.execute('SELECT lead_id FROM team_assignments WHERE user_id=?',(uid,))]
            moves=[r for r in actions if r['action']=='team_move']
            wins=[]
            for lead in carteira:
                if self.stage(lead)!='won': continue
                last=self.db.execute("SELECT * FROM team_audit WHERE lead_id=? AND action='team_move' ORDER BY id DESC LIMIT 1",(lead['id'],)).fetchone()
                if last and last['actor_id']==uid and lower<=last['created']<upper and json.loads(last['detail']).get('to')=='won': wins.append(lead['id'])
            rows.append({'user':user,'leads':len(carteira),'wins':len(wins),
                         'activities':len(actions),'moves':len(moves),
                         'contacts_worked':len({r['lead_id'] for r in actions if r['lead_id'] and r['action'] not in ('team_assign','send','retry','wa_test')}),
                         'overdue':sum(bool(l['followup'] and l['followup']<stamp() and not l['blocked']) for l in carteira),
                         'meetings':self.db.execute('''SELECT count(*) FROM gf_events e JOIN team_assignments a ON a.lead_id=e.lead_id
                             WHERE a.user_id=? AND e.mode='real' AND e.kind='meeting_booked' AND e.created>=? AND e.created<?''',(uid,lower,upper)).fetchone()[0],
                         'last_activity':actions[-1]['created'] if actions else '',
                         'conversion':round(100*len(wins)/len(carteira),1) if carteira else 0})
        rows.sort(key=lambda r:(-r['wins'],-r['contacts_worked'],r['user']['name']))
        audit=[dict(r) for r in self.db.execute('''SELECT a.id,a.created,a.action,a.lead_id,a.detail,u.name actor,l.name contact
            FROM team_audit a JOIN team_users u ON u.id=a.actor_id LEFT JOIN leads l ON l.id=a.lead_id
            WHERE a.created>=? AND a.created<? ORDER BY a.id DESC LIMIT 500''',(lower,upper))]
        return {'rows':rows,'audit':audit,'start':lower,'end':end}

    def manage_user(self, actor, data):
        action=data['action']
        if action=='team_user_create':
            name=str(data.get('name','')).strip()
            username=str(data.get('username','')).strip().lower()
            if not name or len(name)>100 or not username.isascii() or not 3<=len(username)<=60 or not all(c.isalnum() or c in '._-' for c in username):
                raise ValueError('Informe nome e usuário com 3 a 60 letras, números, ponto, hífen ou sublinhado.')
            encoded=password_hash(data.get('password'))
            permissions=data.get('permissions',DEFAULT_PERMISSIONS)
            if not isinstance(permissions,list) or any(p not in PERMISSIONS for p in permissions): raise ValueError('Permissões inválidas.')
            with self.db:
                uid=self.db.execute('INSERT INTO team_users(name,username,password,role,permissions,must_change,created) VALUES (?,?,?,?,?,1,?)',
                                    (name,username,encoded,'seller',json.dumps(permissions),stamp())).lastrowid
            self.audit(actor,action,detail={'user_id':uid})
            return {'ok':True,'id':uid}
        uid=int(data.get('user_id',0))
        target=self.db.execute('SELECT * FROM team_users WHERE id=?',(uid,)).fetchone()
        if not target or target['role']=='manager': raise ValueError('A conta do gerente não pode ser alterada por esta ação.')
        if action=='team_user_update':
            permissions=data.get('permissions',json.loads(target['permissions']))
            active=data.get('active',bool(target['active']))
            goal=int(data.get('target',target['target']))
            if not isinstance(active,bool) or not isinstance(permissions,list) or any(p not in PERMISSIONS for p in permissions) or not 0<=goal<=100000: raise ValueError('Confira permissões e meta mensal.')
            with self.db:
                self.db.execute('UPDATE team_users SET active=?,permissions=?,target=? WHERE id=?',(int(active),json.dumps(permissions),goal,uid))
                if active!=bool(target['active']) or set(permissions)!=set(json.loads(target['permissions'])):  # só a meta mudou: a sessão continua
                    self.db.execute('DELETE FROM team_sessions WHERE user_id=?',(uid,))
        elif action=='team_user_password':
            encoded=password_hash(data.get('password'))
            with self.db:
                self.db.execute('UPDATE team_users SET password=?,must_change=1 WHERE id=?',(encoded,uid))
                self.db.execute('DELETE FROM team_sessions WHERE user_id=?',(uid,))
        elif action=='team_user_mfa_reset':
            # Celular e códigos de recuperação perdidos: no próximo acesso a pessoa cadastra um autenticador novo.
            with self.db:
                self.db.execute('DELETE FROM team_mfa_recovery WHERE user_id=?',(uid,))
                self.db.execute('DELETE FROM team_mfa WHERE user_id=?',(uid,))
                self.db.execute('DELETE FROM team_mfa_challenges WHERE user_id=?',(uid,))
                self.db.execute('DELETE FROM team_sessions WHERE user_id=?',(uid,))
        else: raise ValueError('Ação de usuário inválida.')
        self.audit(actor,action,detail={'user_id':uid})
        return {'ok':True}


def allowed(user, permission):
    return user['role']=='manager' or permission in user['permissions']


# Explicit allowlist. Every seller operation has a permission and object ownership check.
SELLER_ACTIONS={
    'create':'create','gf_profile':'edit','profile':'edit','notes':'edit','block':'edit','gf_secret_note':'edit',
    'pause':'message','send':'message','retry':'message','gf_mail_draft':'message',
    'gf_mail_send':'message','gf_mail_cancel':'message','gf_start_real':'message',
    'gf_google_authorize':'book','gf_google_forget':'book','gf_sync':'book','gf_calendar_read':'book','gf_connection_test':'book',
    'gf_calendar_save':'book','gf_calendar_cancel':'book','gf_slots':'book','gf_book':'book','cancel':'book','team_move':'move','gf_outcome':'move',
    'gf_import_preview':'import','gf_import_commit':'import',
    'cadence_assign':'cadence','cadence_next':'cadence','cadence_cancel':'cadence','gf_metrics':None,
}


def authorize(store,user,data):
    action=data.get('action')
    if not isinstance(action,str): raise ValueError('Ação inválida.')
    if user['role']=='manager': return
    if action not in SELLER_ACTIONS: raise AccessError('Esta ação é exclusiva do gerente.')
    if action=='gf_connection_test' and data.get('kind')!='google': raise AccessError('Esta conexão é exclusiva do gerente.')
    permission='create' if action=='gf_profile' and not data.get('id') else SELLER_ACTIONS[action]
    if permission and not allowed(user,permission): raise AccessError('Seu perfil não tem permissão para esta ação.')
    if data.get('id') or action in ('team_move','gf_outcome','notes','pause','block','send','retry','profile','gf_book','gf_calendar_save','gf_calendar_cancel','gf_slots','cancel','gf_start_real','gf_mail_draft','cadence_assign','cadence_next','cadence_cancel'):
        store.require_lead(user,int(data.get('id') or 0))
    if action in ('gf_mail_send','gf_mail_cancel'):
        row=store.db.execute('SELECT lead_id FROM gf_mail WHERE id=?',(str(data.get('mail','')),)).fetchone()
        if not row: raise ValueError('Mensagem não encontrada.')
        store.require_lead(user,row['lead_id'])
    if action=='gf_import_commit' and not store.db.execute('SELECT 1 FROM team_imports WHERE batch=? AND user_id=?',(str(data.get('batch','')),user['id'])).fetchone():
        raise AccessError('Esta importação pertence a outro usuário.')


def scoped_state(store,user):
    ids=store.visible_ids(user)
    scope=None if user['role']=='manager' else ids
    workspace=store.workspace(scope)
    workspace['meta']={k:v for k,v in workspace['meta'].items() if int(k) in ids}
    workspace['history']=[r for r in workspace['history'] if r['lead_id'] in ids]
    workspace['runs']=[r for r in workspace['runs'] if r['lead_id'] in ids]
    if user['role']!='manager': workspace['usage']=[]
    commercial=store.snapshot(scope)
    commercial['profiles']={k:v for k,v in commercial['profiles'].items() if int(k) in ids}
    commercial['real_lead_ids']=[i for i in commercial['real_lead_ids'] if i in ids]
    commercial['mail']=[m for m in commercial['mail'] if m['lead_id'] in ids]
    meetings=[m for m in store.meetings() if m['lead_id'] in ids]
    mids={r['id'] for r in store.db.execute('SELECT id,lead_id FROM meetings') if r['lead_id'] in ids}
    commercial['calendar']=[m for m in commercial['calendar'] if m['meeting_id'] in mids]
    if user['role']!='manager':
        commercial.update(examples=[],knowledge=[],model=None,connections={'values':{},'automation':{'enabled':bool(store.credentials.automation['enabled'])},'configured':{'google':store.credentials.ready('google')},'checked':{'google':store.credentials.checked['google']} if 'google' in store.credentials.checked else {},'google_app_ready':store.credentials.public().get('google_app_ready',False)})
    return {'user':user,'leads':[l for l in store.leads() if l['id'] in ids], 'meetings':meetings,
            'workspace':workspace,'commercial':commercial,'team':store.team_state(user),
            'lead_temperature':store.lead_temperatures(ids),
            'luiza_info':store.luiza_info(ids),
            'luiza':store.luiza_stats() if user['role']=='manager' else None,
            'luiza_recent':store.luiza_recent() if user['role']=='manager' else [],
            'proposals':agents.review_list(store.db) if user['role']=='manager' else [],
            **secret_notes.state(store.db,ids)}
