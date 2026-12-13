"""Agentes do Grupo França: chaves de serviço, propostas pendentes e auditoria própria.

Regras:
- Agente nunca altera lead, estágio, contato ou pipeline existente. Só lê e cria propostas pendentes.
  Exceção: token com leads:create insere contatos NOVOS (com telefone ou e-mail e fonte), nada mais.
  Campos aceitos: os de commercial.ALIASES (inclui "notes", até NOTES_MAX caracteres, gravado em leads.notes).
  Chave desconhecida ou valor que não seja texto recusa a linha com o motivo em "skipped".
- Só o gerente aprova ou rejeita, por /api/action (sessão + MFA). O token de agente não abre essa rota.
- Temperatura oficial só muda por aprovação. Enquanto não houver, vale a base calculada na leitura.
"""
import hashlib
import json
import secrets
from .database import sqlite3

from .core import stamp
from .temperature import FACTS_SQL, temperature

SCOPES = ('leads:read', 'facts:read', 'proposals:create:temperatura')
# Escopo de escrita: nunca entra por padrão, só quando pedido em --escopos.
CREATE_SCOPE = 'leads:create'
MAX_LOTE = 50
MAX_DIA = 100
ORDER = {'frio': 0, 'morno': 1, 'quente': 2}
MAX_JUSTIFICATIVA = 2000
MAX_EVIDENCIAS = 20
MAX_TRECHO = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS gf_agent_keys (
  id INTEGER PRIMARY KEY, agent TEXT NOT NULL UNIQUE, token_hash TEXT NOT NULL,
  scopes TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, last_used TEXT);
CREATE TABLE IF NOT EXISTS gf_proposals (
  id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id),
  agent TEXT NOT NULL, tipo TEXT NOT NULL CHECK(tipo IN ('temperatura')),
  valor_proposto TEXT NOT NULL CHECK(valor_proposto IN ('frio','morno','quente')),
  valor_base TEXT NOT NULL CHECK(valor_base IN ('frio','morno','quente')),
  fatos_contados INTEGER NOT NULL,
  justificativa TEXT NOT NULL, evidencias TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL CHECK(status IN ('pendente','aprovada','rejeitada','obsoleta')),
  created TEXT NOT NULL, decided_at TEXT, decided_by INTEGER REFERENCES team_users(id),
  motivo TEXT NOT NULL DEFAULT '', valor_anterior TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS gf_proposals_open ON gf_proposals(lead_id, tipo) WHERE status='pendente';
CREATE TABLE IF NOT EXISTS gf_lead_temperature (
  lead_id INTEGER PRIMARY KEY REFERENCES leads(id),
  valor TEXT NOT NULL CHECK(valor IN ('frio','morno','quente')),
  proposal_id INTEGER NOT NULL REFERENCES gf_proposals(id),
  approved_by INTEGER NOT NULL REFERENCES team_users(id), updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS gf_agent_audit (
  id INTEGER PRIMARY KEY, agent TEXT NOT NULL, action TEXT NOT NULL,
  lead_id INTEGER, detail TEXT NOT NULL DEFAULT '{}', result TEXT NOT NULL, created TEXT NOT NULL);
"""


class AgentError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def ensure(db):
    db.executescript(SCHEMA)


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_key(db, agent, scopes=SCOPES):
    """Gera (ou substitui) o token do agente. Devolve o token uma única vez; no banco fica só o hash."""
    unknown = set(scopes) - set(SCOPES) - {CREATE_SCOPE}
    if unknown:
        raise ValueError('Escopo desconhecido: ' + ', '.join(sorted(unknown)))
    token = secrets.token_urlsafe(32)
    with db:
        db.execute("""INSERT INTO gf_agent_keys(agent,token_hash,scopes,active,created) VALUES (?,?,?,1,?)
                      ON CONFLICT(agent) DO UPDATE SET token_hash=excluded.token_hash, scopes=excluded.scopes,
                      active=1, created=excluded.created""", (agent, _hash(token), ','.join(scopes), stamp()))
    return token


def revoke_key(db, agent):
    with db:
        db.execute('UPDATE gf_agent_keys SET active=0 WHERE agent=?', (agent,))


def authenticate(db, authorization):
    """Bearer token -> chave do agente. Token ausente, inválido ou revogado vira 401."""
    if not authorization.startswith('Bearer ') or len(authorization) > 200:
        raise AgentError(401, 'Token de agente obrigatório.')
    row = db.execute('SELECT * FROM gf_agent_keys WHERE token_hash=? AND active=1', (_hash(authorization[7:].strip()),)).fetchone()
    if not row:
        raise AgentError(401, 'Token de agente inválido ou revogado.')
    with db:
        db.execute('UPDATE gf_agent_keys SET last_used=? WHERE id=?', (stamp(), row['id']))
    return {'agent': row['agent'], 'scopes': set(row['scopes'].split(','))}


def require(agent, scope):
    if scope not in agent['scopes']:
        raise AgentError(403, 'Este agente não tem permissão para esta operação.')


def audit(db, agent, action, lead_id, detail, result):
    with db:
        db.execute('INSERT INTO gf_agent_audit(agent,action,lead_id,detail,result,created) VALUES (?,?,?,?,?,?)',
                   (agent, action, lead_id, json.dumps(detail, ensure_ascii=False), result, stamp()))


# --- criação de contatos ------------------------------------------------------------------------

def create_leads(store, agent, body):
    """Insere só contatos novos, atribuídos ao gerente. Não altera nem apaga nada."""
    from .commercial import ALIASES  # import local: commercial importa este módulo
    require(agent, CREATE_SCOPE)
    rows = body.get('leads') if isinstance(body, dict) else None
    if not isinstance(rows, list) or not rows or len(rows) > MAX_LOTE or not all(isinstance(r, dict) for r in rows):
        raise AgentError(422, 'Envie de 1 a %d contatos em "leads".' % MAX_LOTE)
    db = store.db
    created, skipped = [], []
    db.execute('BEGIN IMMEDIATE')
    try:
        manager = db.execute("SELECT id,name FROM team_users WHERE role='manager' AND active=1 ORDER BY id LIMIT 1").fetchone()
        if not manager:
            raise AgentError(409, 'Não há gerente ativo para receber os contatos.')
        today = db.execute("SELECT detail FROM gf_agent_audit WHERE agent=? AND action='criar_leads' AND result='ok' AND created>=?",
                           (agent['agent'], stamp()[:10])).fetchall()
        left = MAX_DIA - sum(len(json.loads(r[0])['ids']) for r in today)
        for number, raw in enumerate(rows, 1):
            try:
                unknown = sorted(str(key) for key in raw if key not in ALIASES)
                if unknown:
                    raise ValueError('Campos não aceitos: %s.' % ', '.join(unknown)[:300])
                wrong = [key for key, value in raw.items() if value is not None and not isinstance(value, str)]
                if wrong:
                    raise ValueError('Campo "%s" deve ser texto.' % wrong[0])
                row = store.validate_profile({**raw, 'owner': manager['name']})
                if not (row['contact'] or row['email']):
                    raise ValueError('Sem telefone nem e-mail.')
                if not row['source']:
                    raise ValueError('Sem fonte do dado.')
            except ValueError as exc:
                skipped.append({'item': number, 'motivo': str(exc)})
                continue
            if store.duplicate(row):
                skipped.append({'item': number, 'motivo': 'Contato já cadastrado.'})
            elif len(created) >= left:
                skipped.append({'item': number, 'motivo': 'Limite diário de %d contatos.' % MAX_DIA})
            else:
                lid = store.insert_profile(row)
                db.execute('INSERT INTO team_assignments VALUES (?,?)', (lid, manager['id']))
                created.append(lid)
        db.execute('INSERT INTO gf_agent_audit(agent,action,lead_id,detail,result,created) VALUES (?,?,NULL,?,?,?)',
                   (agent['agent'], 'criar_leads', json.dumps({'ids': created}), 'ok', stamp()))
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return {'created': len(created), 'ids': created, 'skipped': skipped}


# --- leitura -----------------------------------------------------------------------------------

def fact_count(db, lid):
    return db.execute('SELECT count(*) FROM gf_lead_info WHERE lead_id=? AND ' + FACTS_SQL, (lid,)).fetchone()[0]  # noqa: S608


def base(db, lid):
    n = fact_count(db, lid)
    return temperature(n), n


def official_map(db, ids):
    ids = sorted(ids)
    if not ids:
        return {}
    rows = db.execute('SELECT lead_id,valor FROM gf_lead_temperature WHERE lead_id IN (%s)' % ','.join('?' * len(ids)), ids)  # noqa: S608
    return {r[0]: r[1] for r in rows}


def lead_view(db, lid, with_facts):
    lead = db.execute('SELECT * FROM leads WHERE id=?', (lid,)).fetchone()
    if not lead:
        raise AgentError(404, 'Contato não encontrado.')
    stage = db.execute('SELECT stage FROM team_stages WHERE lead_id=?', (lid,)).fetchone()
    valor, n = base(db, lid)
    official = official_map(db, [lid]).get(lid)
    view = {'id': lid, 'name': lead['name'], 'company': lead['company'], 'origin': lead['origin'],
            'target': lead['target'], 'phase': lead['phase'], 'stage': stage[0] if stage else None,
            'updated': lead['updated'], 'nao_contatar': bool(lead['blocked'] or lead['paused']),
            'temperatura': official or valor, 'temperatura_oficial': official,
            'temperatura_base': {'valor': valor, 'fatos_contados': n}}
    if with_facts:
        view['fatos'] = [dict(r) for r in db.execute(
            'SELECT field campo, value valor, created em FROM gf_lead_info WHERE lead_id=? AND ' + FACTS_SQL + ' ORDER BY field', (lid,))]  # noqa: S608
        proxima = db.execute("SELECT value FROM gf_lead_info WHERE lead_id=? AND field='next_action'", (lid,)).fetchone()
        view['proxima_acao'] = proxima[0] if proxima else None  # ação futura: fora da contagem
        view['historico'] = [dict(r) for r in db.execute(
            'SELECT kind, created FROM gf_events WHERE lead_id=? ORDER BY id DESC LIMIT 50', (lid,))]
    return view


def leads_page(db, after, limit):
    rows = db.execute('SELECT id FROM leads WHERE id>? ORDER BY id LIMIT ?', (after, limit)).fetchall()
    return [lead_view(db, r[0], False) for r in rows]


# --- propostas -----------------------------------------------------------------------------------

def _text(value, limit, name):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise AgentError(422, f'{name} inválido (texto de 1 a {limit} caracteres).')
    return value.strip()


def create_proposal(db, agent, body):
    require(agent, 'proposals:create:temperatura')
    if not isinstance(body, dict):
        raise AgentError(422, 'Corpo inválido.')
    lid, valor = body.get('lead_id'), body.get('valor')
    if not isinstance(lid, int) or body.get('tipo') != 'temperatura':
        raise AgentError(422, 'Informe lead_id (número) e tipo "temperatura".')
    if valor not in ORDER:
        raise AgentError(422, 'valor deve ser frio, morno ou quente.')
    justificativa = _text(body.get('justificativa'), MAX_JUSTIFICATIVA, 'justificativa')
    evidencias = body.get('evidencias')
    if not isinstance(evidencias, list) or not 1 <= len(evidencias) <= MAX_EVIDENCIAS:
        raise AgentError(422, f'Informe de 1 a {MAX_EVIDENCIAS} evidências.')
    lead = db.execute('SELECT blocked, paused FROM leads WHERE id=?', (lid,)).fetchone()
    if not lead:
        raise AgentError(404, 'Contato não encontrado.')
    if lead['blocked'] or lead['paused']:
        raise AgentError(403, 'Contato bloqueado ou pausado: não cabe proposta.')
    valor_base, n = base(db, lid)
    if abs(ORDER[valor] - ORDER[valor_base]) > 1:
        raise AgentError(422, 'A proposta pode subir ou descer no máximo um nível em relação à base.')
    clean = []
    for ev in evidencias:
        if not isinstance(ev, dict):
            raise AgentError(422, 'Evidência inválida.')
        campo, trecho = _text(ev.get('campo'), 60, 'campo'), _text(ev.get('trecho'), MAX_TRECHO, 'trecho')
        if campo == 'next_action':
            raise AgentError(422, 'next_action é ação futura, não evidência de fato.')
        row = db.execute('SELECT value FROM gf_lead_info WHERE lead_id=? AND field=?', (lid, campo)).fetchone()
        if not row or trecho.lower() not in row[0].lower():
            raise AgentError(422, f'Evidência não confere com os fatos registrados no campo "{campo}".')
        clean.append({'campo': campo, 'trecho': trecho})
    try:
        with db:
            cur = db.execute("""INSERT INTO gf_proposals(lead_id,agent,tipo,valor_proposto,valor_base,fatos_contados,
                             justificativa,evidencias,status,created) VALUES (?,?,?,?,?,?,?,?,'pendente',?)""",
                             (lid, agent['agent'], 'temperatura', valor, valor_base, n, justificativa,
                              json.dumps(clean, ensure_ascii=False), stamp()))
    except sqlite3.IntegrityError:
        raise AgentError(409, 'Já existe uma proposta pendente de temperatura para este contato.')
    return cur.lastrowid


def agent_proposals(db, agent, lead_id=None):
    sql = 'SELECT id,lead_id,valor_proposto,valor_base,fatos_contados,status,created,decided_at,motivo FROM gf_proposals WHERE agent=?'
    args = [agent['agent']]
    if lead_id is not None:
        sql += ' AND lead_id=?'
        args.append(lead_id)
    return [dict(r) for r in db.execute(sql + ' ORDER BY id DESC LIMIT 100', args)]


def review_list(db, limit=100):
    """Tela de aprovações (gerente): pendentes primeiro, depois as decididas mais recentes."""
    rows = db.execute("""SELECT p.*, l.name, l.company FROM gf_proposals p JOIN leads l ON l.id=p.lead_id
                         ORDER BY (p.status='pendente') DESC, p.id DESC LIMIT ?""", (limit,)).fetchall()
    return [{**dict(r), 'evidencias': json.loads(r['evidencias'])} for r in rows]


# --- decisão humana (gerente, via /api/action) ------------------------------------------------------

def decide(db, manager, proposal_id, approve, motivo=''):
    row = db.execute('SELECT * FROM gf_proposals WHERE id=?', (proposal_id,)).fetchone()
    if not row:
        raise ValueError('Proposta não encontrada.')
    if row['status'] != 'pendente':
        raise ValueError('Esta proposta já foi decidida.')
    lid = row['lead_id']
    detail = {'proposal_id': proposal_id, 'agent': row['agent'], 'tipo': row['tipo'],
              'proposto': row['valor_proposto'], 'base': row['valor_base'], 'fatos': row['fatos_contados'],
              'justificativa': row['justificativa'], 'motivo': (motivo or '')[:500]}
    if not approve:
        with db:
            if db.execute("UPDATE gf_proposals SET status='rejeitada', decided_at=?, decided_by=?, motivo=? WHERE id=? AND status='pendente'",
                          (stamp(), manager['id'], detail['motivo'], proposal_id)).rowcount != 1:
                raise ValueError('Esta proposta já foi decidida.')
            _team_audit(db, manager, 'agent_proposal_reject', lid, detail)
        return {'ok': True, 'status': 'rejeitada'}
    valor_now, n_now = base(db, lid)
    if valor_now != row['valor_base'] or n_now != row['fatos_contados']:
        with db:  # a proposta fica registrada como obsoleta; não é aplicada
            db.execute("UPDATE gf_proposals SET status='obsoleta', decided_at=?, decided_by=?, motivo=? WHERE id=? AND status='pendente'",
                       (stamp(), manager['id'], 'Os fatos do contato mudaram desde a proposta.', proposal_id))
        raise ValueError('Os fatos do contato mudaram desde a proposta. Ela foi marcada como obsoleta e não foi aplicada.')
    anterior = official_map(db, [lid]).get(lid) or row['valor_base']
    detail['anterior'] = anterior
    with db:
        if db.execute("UPDATE gf_proposals SET status='aprovada', decided_at=?, decided_by=?, valor_anterior=? WHERE id=? AND status='pendente'",
                      (stamp(), manager['id'], anterior, proposal_id)).rowcount != 1:
            raise ValueError('Esta proposta já foi decidida.')
        db.execute("""INSERT INTO gf_lead_temperature(lead_id,valor,proposal_id,approved_by,updated) VALUES (?,?,?,?,?)
                      ON CONFLICT(lead_id) DO UPDATE SET valor=excluded.valor, proposal_id=excluded.proposal_id,
                      approved_by=excluded.approved_by, updated=excluded.updated""",
                   (lid, row['valor_proposto'], proposal_id, manager['id'], stamp()))
        _team_audit(db, manager, 'agent_proposal_approve', lid, detail)
    return {'ok': True, 'status': 'aprovada', 'temperatura': row['valor_proposto']}


def _team_audit(db, manager, action, lid, detail):
    db.execute('INSERT INTO team_audit(actor_id,lead_id,action,detail,created) VALUES (?,?,?,?,?)',
               (manager['id'], lid, action, json.dumps(detail, ensure_ascii=False), stamp()))
