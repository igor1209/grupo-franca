"""Commercial extension: additive migrations, imports, real operations and own AI."""
import csv
import email
import io
import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta
from email.policy import default

from . import franca_ai as ai
from .database import sqlite3
from .connectors import Credentials, GoogleCalendar, Mail, RemoteError, email_address, mail_body
from .core import DEFAULTS, PHASES, Provider, Store, TZ, apply_turn, contact_key, norm, now, owner_names, stamp

RUNTIME = Credentials()
PHASES.update(goal='Objetivo comercial', timing='Prazo da melhoria')
from . import agents
from .temperature import FACTS_SQL, temperature  # regra canônica: ver backend/temperature.py


PROFILE_FIELDS = ('email', 'segment', 'source', 'goal', 'timing', 'qualified', 'outcome', 'reason')
ALIASES = {
    'name': ('nome', 'nome do contato', 'contato nome', 'name'),
    'company': ('empresa', 'nome empresa', 'nome da empresa', 'razao social', 'company'),
    'contact': ('contato', 'telefone', 'telefone / contato', 'whatsapp', 'celular', 'phone'),
    'email': ('email', 'e-mail', 'correio'),
    'segment': ('segmento', 'nicho', 'segment'),
    'source': ('fonte', 'fonte de captacao', 'source'),
    'origin': ('origem', 'origin'), 'target': ('publico', 'perfil', 'target'),
    'owner': ('responsavel', 'owner'), 'tags': ('tags', 'etiquetas'),
    'notes': ('notas', 'notes', 'observacao', 'observacoes', 'obs'),
}
FIELD_LABELS = {'name': 'Nome', 'company': 'Empresa', 'contact': 'Telefone / contato', 'email': 'E-mail',
                'segment': 'Segmento', 'source': 'Fonte', 'origin': 'Origem', 'target': 'Público',
                'owner': 'Responsável', 'tags': 'Tags', 'notes': 'Notas'}
NOTES_MAX = 2000
FIELD_MAX = {'tags': 300, 'notes': NOTES_MAX}


def identity(value):
    value = str(value).strip()
    if '@' in value:
        return 'email:' + email_address(value)
    digits = re.sub(r'\D', '', value)
    if len(digits) in (10, 11):
        digits = '55' + digits
    return 'phone:' + digits if len(digits) >= 8 else ''


class WorkspaceStore(Store):
    """Additive tables keep the desktop database compatible."""
    def __init__(self, path):
        super().__init__(path)
        agents.ensure(self.db)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS lead_meta (
            lead_id INTEGER PRIMARY KEY REFERENCES leads(id), tags TEXT NOT NULL DEFAULT '',
            owner TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS cadences (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, steps TEXT NOT NULL, created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS cadence_runs (
            id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id),
            cadence_id INTEGER NOT NULL REFERENCES cadences(id), step INTEGER NOT NULL DEFAULT 0,
            due TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active');
        CREATE UNIQUE INDEX IF NOT EXISTS uq_run_active ON cadence_runs(lead_id) WHERE status='active';
        """)

    def workspace(self, ids=None):
        # ids: carteira do vendedor; filtra antes do LIMIT (senão os registros dos outros empurram os dele para fora).
        scope = None if ids is None else json.dumps(sorted(ids))
        return {
            'meta': {str(r['lead_id']): dict(r) for r in self.db.execute('SELECT * FROM lead_meta')},
            'cadences': [dict(r) for r in self.db.execute('SELECT * FROM cadences ORDER BY id DESC')],
            'runs': [dict(r) for r in self.db.execute('SELECT * FROM cadence_runs ORDER BY due')],
            'history': [dict(r) for r in self.db.execute("SELECT m.*,l.name,l.company,l.contact FROM messages m JOIN leads l ON l.id=m.lead_id WHERE ?1 IS NULL OR m.lead_id IN (SELECT value FROM json_each(?1)) ORDER BY m.id DESC LIMIT 2000", (scope,))],
            'usage': [dict(r) for r in self.db.execute('SELECT * FROM usage ORDER BY id DESC LIMIT 1000')],
        }

    def workspace_action(self, data):
        action = data.get('action')
        if action == 'cadence_save':
            name = str(data.get('name', '')).strip()
            steps = data.get('steps', [])
            if not name or len(name)>120 or not isinstance(steps,list) or not 1<=len(steps)<=20:
                raise ValueError('Informe um nome e de 1 a 20 etapas.')
            clean=[]
            for step in steps:
                if not isinstance(step, dict): raise ValueError('Etapa inválida.')
                kind=step.get('kind')
                hours=int(step.get('hours',0))
                text=str(step.get('text','')).strip()
                if kind not in ('task','wait','message') or not 0<=hours<=720 or len(text)>4000 or (kind!='wait' and not text):
                    raise ValueError('Confira o tipo, texto e prazo das etapas.')
                clean.append({'kind':kind,'hours':hours,'text':text})
            with self.db:
                self.db.execute('INSERT INTO cadences(name,steps,created) VALUES (?,?,?)',(name,json.dumps(clean,ensure_ascii=False),now().isoformat()))
            return {'ok':True}
        lid=int(data.get('id',0))
        lead=self.lead(lid)
        if not lead: raise ValueError('Selecione um contato válido.')
        if action == 'profile':
            from .core import contact_key
            values={k:str(data.get(k,lead[k])).strip() for k in ('name','company','contact','origin','target')}
            if not (values['name'] or values['company']) or any(len(v)>160 for v in values.values()) or values['origin'] not in ('Inbound','Outbound') or values['target'] not in ('B2B','B2C','Ambos'):
                raise ValueError('Confira o cadastro do contato.')
            tags=str(data.get('tags','')).strip()
            if len(tags)>300: raise ValueError('O campo Tags (tags) excede 300 caracteres.')  # antes cortava sem avisar
            owner=str(data.get('owner') or self.default_owner()).strip()[:100]
            values['contact_key']=contact_key(values['contact'])
            self.update(lid,**values)
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO lead_meta VALUES (?,?,?)',(lid,tags,owner))
        elif action == 'block':
            if lead['blocked']: raise ValueError('Este contato já está bloqueado.')
            self.update(lid,blocked=1,paused=1,phase='stopped',followup='')
            with self.db:
                self.db.execute("UPDATE cadence_runs SET status='cancelled' WHERE lead_id=? AND status='active'",(lid,))
            self.message(lid,'human','Contato incluído na lista de não contatar.','Operação interna')
        elif action == 'cadence_assign':
            if lead['blocked'] or lead['paused']: raise ValueError('Contato pausado ou bloqueado.')
            cid=int(data.get('cadence',0))
            row=self.db.execute('SELECT * FROM cadences WHERE id=?',(cid,)).fetchone()
            if not row: raise ValueError('Cadência não encontrada.')
            first=json.loads(row['steps'])[0]
            due=(now()+timedelta(hours=first['hours'])).isoformat()
            with self.db:
                self.db.execute('INSERT INTO cadence_runs(lead_id,cadence_id,due) VALUES (?,?,?)',(lid,cid,due))
        elif action in ('cadence_next','cadence_cancel'):
            row=self.db.execute("SELECT r.*,c.steps FROM cadence_runs r JOIN cadences c ON c.id=r.cadence_id WHERE r.lead_id=? AND r.status='active'",(lid,)).fetchone()
            if not row: raise ValueError('Sem cadência ativa.')
            if action=='cadence_cancel':
                with self.db: self.db.execute("UPDATE cadence_runs SET status='cancelled' WHERE id=?",(row['id'],))
            else:
                if lead['blocked'] or lead['paused']: raise ValueError('Retome o contato antes de concluir uma etapa.')
                steps=json.loads(row['steps'])
                if steps[row['step']]['kind']=='wait' and row['due']>now().isoformat(): raise ValueError('O prazo desta espera ainda não terminou.')
                nxt=row['step']+1
                with self.db:
                    self.db.execute('UPDATE cadence_runs SET step=?,status=?,due=? WHERE id=?',(nxt,'done' if nxt>=len(steps) else 'active',(now()+timedelta(hours=steps[nxt]['hours'] if nxt<len(steps) else 0)).isoformat(),row['id']))
                self.message(lid,'human',f"Etapa {nxt} da cadência concluída manualmente.",'Cadência local')
        else: raise ValueError('Ação inválida.')
        return {'ok':True}


class GrowthStore(WorkspaceStore):
    def __init__(self, path):
        super().__init__(path)
        self.credentials = RUNTIME
        self._busy_cache = None
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS gf_lead_info (
          lead_id INTEGER NOT NULL REFERENCES leads(id), field TEXT NOT NULL, value TEXT NOT NULL,
          created TEXT NOT NULL, PRIMARY KEY(lead_id, field));
        CREATE TABLE IF NOT EXISTS gf_voice_sessions (
          cid TEXT PRIMARY KEY, user_id INTEGER NOT NULL, lead_id INTEGER REFERENCES leads(id),
          seconds INTEGER NOT NULL, created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS gf_profiles (
          lead_id INTEGER PRIMARY KEY REFERENCES leads(id), email TEXT NOT NULL DEFAULT '',
          segment TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '', goal TEXT NOT NULL DEFAULT '',
          timing TEXT NOT NULL DEFAULT '', qualified INTEGER NOT NULL DEFAULT 0,
          outcome TEXT NOT NULL DEFAULT 'open', reason TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS gf_profiles_email ON gf_profiles(lower(email)) WHERE email <> '';
        CREATE TABLE IF NOT EXISTS gf_events (
          id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id), kind TEXT NOT NULL,
          mode TEXT NOT NULL, acquisition TEXT NOT NULL, created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS gf_events_date ON gf_events(created,kind,mode);
        CREATE INDEX IF NOT EXISTS gf_events_lead ON gf_events(lead_id);
        CREATE TABLE IF NOT EXISTS gf_imports (
          id TEXT PRIMARY KEY, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'preview',
          created TEXT NOT NULL, result TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS gf_examples (
          id INTEGER PRIMARY KEY, text TEXT NOT NULL, label TEXT NOT NULL, UNIQUE(text,label));
        CREATE TABLE IF NOT EXISTS gf_models (
          id INTEGER PRIMARY KEY, examples TEXT NOT NULL, created TEXT NOT NULL, evaluation TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS gf_knowledge (
          id INTEGER PRIMARY KEY, question TEXT NOT NULL, answer TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS gf_mail (
          id TEXT PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id), direction TEXT NOT NULL,
          recipient TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL, mode TEXT NOT NULL,
          status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', external_id TEXT NOT NULL UNIQUE,
          reply_to TEXT NOT NULL DEFAULT '', based_on TEXT NOT NULL DEFAULT '', plan TEXT NOT NULL DEFAULT '{}',
          applied INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS gf_receipts (
          account TEXT NOT NULL, validity TEXT NOT NULL, uid INTEGER NOT NULL,
          PRIMARY KEY(account,validity,uid));
        CREATE TABLE IF NOT EXISTS gf_cursors (
          account TEXT PRIMARY KEY, validity TEXT NOT NULL, uid INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS gf_calendar (
          meeting_id INTEGER PRIMARY KEY REFERENCES meetings(id), event_id TEXT NOT NULL UNIQUE,
          operation TEXT NOT NULL DEFAULT 'upsert', status TEXT NOT NULL DEFAULT 'pending',
          attendee TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', link TEXT NOT NULL DEFAULT '',
          updated TEXT NOT NULL, calendar_id TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS gf_system (key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS gf_ready (lead_id INTEGER PRIMARY KEY REFERENCES leads(id));
        CREATE TABLE IF NOT EXISTS gf_attempts (id INTEGER PRIMARY KEY, mail_id TEXT NOT NULL REFERENCES gf_mail(id), created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS gf_mail_lead ON gf_mail(lead_id,direction,created);
        CREATE INDEX IF NOT EXISTS gf_attempts_date ON gf_attempts(created);
        ''')
        # Só grava na primeira abertura: cada requisição abre o banco, e gravar aqui pegaria a trava de escrita.
        if self.db.execute("SELECT 1 FROM gf_system WHERE key='installation'").fetchone() and \
                self.db.execute('SELECT id FROM gf_knowledge LIMIT 1').fetchone():
            return
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO gf_system VALUES (?,?)', ('installation', uuid.uuid4().hex))
            if not self.db.execute('SELECT id FROM gf_knowledge LIMIT 1').fetchone():
                self.db.executemany('INSERT INTO gf_knowledge(question,answer) VALUES (?,?)', [
                    ('preço valor custo orçamento quanto custa', 'O escopo e os valores são definidos em conversa, conforme a necessidade da empresa. Não há preço fixo aprovado nesta base.'),
                    ('garantia resultados cases prazo retorno', 'Não prometemos resultados garantidos. Podemos avaliar os objetivos e os limites do trabalho com você.')])

    def default_owner(self):
        """Responsável padrão dos contatos: o nome do gerente (vazio antes de existir equipe)."""
        try:
            row = self.db.execute("SELECT name FROM team_users WHERE role='manager' ORDER BY id LIMIT 1").fetchone()
        except Exception:
            return ''
        return row[0] if row else ''

    def config(self):
        config = super().config()
        if not self.db.execute("SELECT 1 FROM settings WHERE key='provider'").fetchone():
            config['provider'] = 'França IA'
        return config

    def profile(self, lid):
        row = self.db.execute('SELECT * FROM gf_profiles WHERE lead_id=?', (lid,)).fetchone()
        result = {key: '' for key in PROFILE_FIELDS}
        result.update(qualified=0, outcome='open', lead_id=lid)
        if row:
            result.update(dict(row))
        return result

    def record_info(self, lid, field, value):
        """Keep the latest answer per field; returns (known before, known after)."""
        with self.db:
            before = self.db.execute('SELECT count(*) FROM gf_lead_info WHERE lead_id=? AND ' + FACTS_SQL, (lid,)).fetchone()[0]  # noqa: S608
            self.db.execute('INSERT INTO gf_lead_info(lead_id,field,value,created) VALUES (?,?,?,?) '
                            'ON CONFLICT(lead_id,field) DO UPDATE SET value=excluded.value, created=excluded.created',
                            (lid, field, value, stamp()))
            after = self.db.execute('SELECT count(*) FROM gf_lead_info WHERE lead_id=? AND ' + FACTS_SQL, (lid,)).fetchone()[0]  # noqa: S608
        return before, after

    def record_conversation(self, cid, user_id, lead_id, seconds):
        """One row per Luiza conversation: when, how long, with whom. Never the speech."""
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO gf_voice_sessions(cid,user_id,lead_id,seconds,created) VALUES (?,?,?,?,?)',
                            (cid, user_id, lead_id, max(0, int(seconds)), stamp()))

    def lead_temperatures(self, ids):
        """{lead_id: 'frio'|'morno'|'quente'} for the given contacts that told Luiza something."""
        ids = sorted(ids)
        if not ids:
            return {}
        rows = self.db.execute('SELECT lead_id,count(*) FROM gf_lead_info WHERE ' + FACTS_SQL + ' AND lead_id IN (%s) GROUP BY lead_id'  # noqa: S608
                               % ','.join('?' * len(ids)), ids)
        base = {r[0]: temperature(r[1]) for r in rows}
        base.update(agents.official_map(self.db, ids))  # aprovada pelo gerente vale sobre a base
        return base

    def luiza_info(self, ids):
        """Para a ficha: o que a Luiza registrou de cada contato. Fatos (gf_lead_info) e avisos dela (mensagens 'Luiza · …')."""
        ids = sorted(ids)
        result = {}
        if not ids:
            return result
        marks = ','.join('?' * len(ids))
        for r in self.db.execute('SELECT lead_id,field,value,created FROM gf_lead_info WHERE lead_id IN (%s) ORDER BY field' % marks, ids):  # noqa: S608
            result.setdefault(r['lead_id'], {'facts': [], 'notes': []})['facts'].append(
                {'field': r['field'], 'value': r['value'], 'created': r['created']})
        for r in self.db.execute("SELECT lead_id,text,created FROM messages WHERE provider LIKE 'Luiza%%' AND lead_id IN (%s) ORDER BY id" % marks, ids):  # noqa: S608
            result.setdefault(r['lead_id'], {'facts': [], 'notes': []})['notes'].append({'text': r['text'], 'created': r['created']})
        return result

    def luiza_recent(self, limit=30):
        """Latest Luiza conversations: who, how long, and how much the contact has told us."""
        rows = self.db.execute("""SELECT s.cid,s.created,s.seconds,s.lead_id,COALESCE(l.name,'') name,COALESCE(l.company,'') company,
            (SELECT count(*) FROM gf_lead_info i WHERE i.lead_id=s.lead_id AND i.field NOT IN ('next_action')) known
            FROM gf_voice_sessions s LEFT JOIN leads l ON l.id=s.lead_id
            ORDER BY s.created DESC, s.rowid DESC LIMIT ?""", (limit,)).fetchall()
        official = agents.official_map(self.db, [r['lead_id'] for r in rows if r['lead_id']])
        return [{**dict(r), 'temperature': official.get(r['lead_id']) or (temperature(r['known']) if r['known'] else '')}
                for r in rows]

    def luiza_stats(self):
        """Dashboard numbers for the last 7, 30 and 90 days. Qualified = told us at least one fact."""
        result = {}
        for days in (7, 30, 90):
            since = (now() - timedelta(days=days)).isoformat(timespec='seconds')
            rows = self.db.execute('SELECT seconds,lead_id FROM gf_voice_sessions WHERE created>=?', (since,)).fetchall()
            leads = sorted({r['lead_id'] for r in rows if r['lead_id']})
            known = {r[0]: r[1] for r in self.db.execute(
                'SELECT lead_id,count(*) FROM gf_lead_info WHERE ' + FACTS_SQL + ' AND lead_id IN (%s) GROUP BY lead_id' % ','.join('?' * len(leads)),  # noqa: S608
                leads)} if leads else {}
            total = sum(r['seconds'] for r in rows)
            temperatures = {'frio': 0, 'morno': 0, 'quente': 0}
            official = agents.official_map(self.db, leads)
            for lid in set(known) | set(official):
                temperatures[official.get(lid) or temperature(known[lid])] += 1
            result[days] = {'conversations': len(rows), 'over_30s': sum(1 for r in rows if r['seconds'] >= 30),
                            'seconds_total': total, 'seconds_avg': round(total / len(rows)) if rows else 0,
                            'contacts': len(leads), 'qualified': len(known), 'temperatures': temperatures}
        return result

    def save_profile(self, lid, values):
        clean = {key: values[key] for key in PROFILE_FIELDS if key in values}
        if clean:
            with self.db:
                self.db.execute('INSERT OR IGNORE INTO gf_profiles(lead_id) VALUES (?)', (lid,))
                self.db.execute('UPDATE gf_profiles SET ' + ','.join(key + '=?' for key in clean) + ' WHERE lead_id=?', [*clean.values(), lid])  # noqa: S608

    def event(self, lid, kind, mode):
        source = self.profile(lid)['source'] or self.lead(lid)['origin']
        with self.db:
            self.db.execute('INSERT INTO gf_events(lead_id,kind,mode,acquisition,created) VALUES (?,?,?,?,?)',
                            (lid, kind, mode, source, stamp()))

    def stop_contact(self, lid):
        self.update(lid, blocked=1, paused=1, phase='stopped', followup='')
        with self.db:
            self.db.execute("UPDATE cadence_runs SET status='cancelled' WHERE lead_id=? AND status='active'", (lid,))
            self.db.execute("UPDATE gf_mail SET status='cancelled',error='Contato bloqueado',updated=? WHERE lead_id=? AND status IN ('draft','failed')", (stamp(), lid))

    def duplicate(self, row, exclude=0):
        # Busca pelos índices (leads.contact_key e e-mail do perfil), sem varrer a base inteira.
        # contact_key guarda os dígitos crus; identity() acrescenta 55 a números de 10/11 dígitos.
        contacts, emails = set(), set()
        for key in {identity(row.get(name, '')) for name in ('contact', 'email')} - {''}:
            kind, value = key.split(':', 1)
            contacts.add(value)
            if kind == 'email':
                emails.add(value)
            elif value.startswith('55') and len(value) - 2 in (10, 11):
                contacts.add(value[2:])
        if contacts:
            ids = {r[0] for r in self.db.execute(
                "SELECT id FROM leads WHERE contact_key<>'' AND contact_key IN (%s)" % ','.join('?' * len(contacts)), [*contacts])}  # noqa: S608
            if emails:
                ids |= {r[0] for r in self.db.execute(
                    "SELECT lead_id FROM gf_profiles WHERE email<>'' AND lower(email) IN (%s)" % ','.join('?' * len(emails)), [*emails])}  # noqa: S608
            ids.discard(exclude)
            if not ids:
                return None
            # Mesma ordem de leads(): o mais recente primeiro.
            return self.db.execute('SELECT id FROM leads WHERE id IN (%s) ORDER BY updated DESC,id DESC LIMIT 1' % ','.join('?' * len(ids)), [*ids]).fetchone()[0]  # noqa: S608
        company, name = norm(row.get('company', '')), norm(row.get('name', ''))
        if not company:
            return None
        for lead in self.db.execute("SELECT l.id,l.company,l.name FROM leads l LEFT JOIN gf_profiles p ON p.lead_id=l.id "
                                    "WHERE l.contact='' AND COALESCE(p.email,'')='' AND l.id<>? ORDER BY l.updated DESC,l.id DESC", (exclude,)):
            if company == norm(lead['company']) and name == norm(lead['name']):
                return lead['id']
        return None

    def validate_profile(self, values):
        clean = {key: str(values.get(key, '')).strip() for key in ALIASES}
        if not (clean['name'] or clean['company']):
            raise ValueError('Informe o nome ou a empresa.')
        for key, value in clean.items():
            if len(value) > FIELD_MAX.get(key, 160):
                raise ValueError(f'O campo {FIELD_LABELS[key]} ({key}) excede {FIELD_MAX.get(key, 160)} caracteres.')
        clean['origin'] = clean['origin'].capitalize() or 'Outbound'
        clean['target'] = clean['target'].upper() or 'Ambos'
        if clean['target'] == 'AMBOS':
            clean['target'] = 'Ambos'
        if clean['origin'] not in ('Inbound', 'Outbound') or clean['target'] not in ('B2B', 'B2C', 'Ambos'):
            raise ValueError('Confira Origem (Inbound/Outbound) e Público (B2B/B2C/Ambos).')
        if clean['email']:
            clean['email'] = email_address(clean['email'])
        elif '@' in clean['contact']:
            clean['email'] = email_address(clean['contact'])
        if clean['contact'] and not identity(clean['contact']):
            raise ValueError('Informe um telefone com DDD ou um e-mail no campo de contato.')
        clean['owner'] = clean['owner'] or self.default_owner()
        return clean

    def insert_profile(self, row):
        cursor = self.db.execute('''INSERT INTO leads(name,company,contact,contact_key,origin,target,phase,notes,created,updated)
          VALUES (?,?,?,?,?,?,?,?,?,?)''', (row['name'], row['company'], row['contact'] or row['email'],
          contact_key(row['contact'] or row['email']), row['origin'], row['target'],
          'opening' if row['origin'] == 'Outbound' else 'need', row.get('notes', ''), stamp(), stamp()))
        lid = cursor.lastrowid
        self.db.execute('INSERT INTO lead_meta(lead_id,tags,owner) VALUES (?,?,?)', (lid, row['tags'], row['owner']))
        self.db.execute('INSERT INTO gf_profiles(lead_id,email,segment,source) VALUES (?,?,?,?)', (lid, row['email'], row['segment'], row['source']))
        self.db.execute('INSERT INTO messages(lead_id,role,text,created,provider) VALUES (?,?,?,?,?)',
                        (lid, 'assistant', self.config()[row['origin'].lower()], stamp(), 'Rascunho de abordagem · não enviado'))
        return lid

    def import_preview(self, data):
        text = str(data.get('csv', '')).lstrip('\ufeff')
        if not text.strip() or len(text) > 800000:
            raise ValueError('Envie um CSV UTF-8 de até 800 mil caracteres e 500 contatos.')
        try:
            dialect = csv.Sniffer().sniff(text[:12000], delimiters=';,\t')
            reader = csv.DictReader(io.StringIO(text), dialect=dialect)
            headers = reader.fieldnames or []
            if len(headers) != len(set(headers)) or not headers:
                raise ValueError('Cabeçalhos vazios ou repetidos.')
            mapping = data.get('mapping') or {key: next((h for h in headers if norm(h) in names), '') for key, names in ALIASES.items()}
            if not isinstance(mapping, dict) or not all(isinstance(v, str) for v in mapping.values()):
                raise ValueError('Mapeamento de colunas inválido.')
            rows, seen = [], set()
            for number, raw in enumerate(reader, 2):
                if number > 501:
                    raise ValueError('Divida o arquivo em lotes de até 500 contatos.')
                if not any(str(value or '').strip() for value in raw.values()):
                    continue
                row = {key: raw.get(mapping.get(key), '') or '' for key in ALIASES}
                item = {'line': number, 'row': row, 'status': 'ready', 'reason': ''}
                try:
                    row = self.validate_profile(row)
                    item['row'] = row
                    keys = {identity(row['contact']), identity(row['email'])} - {''}
                    fallback = 'name:' + norm(row['company'] + '|' + row['name'])
                    used = keys or {fallback}
                    duplicate = self.duplicate(row)
                    if duplicate or used & seen:
                        item.update(status='duplicate', reason=f'Contato já cadastrado (ID {duplicate}).' if duplicate else 'Repetido neste arquivo.')
                    seen.update(used)
                except ValueError as exc:
                    item.update(status='invalid', reason=str(exc))
                rows.append(item)
        except csv.Error:
            raise ValueError('CSV inválido. Use cabeçalhos e separador vírgula, ponto e vírgula ou tabulação.') from None
        if not rows:
            raise ValueError('O arquivo não contém contatos.')
        batch = uuid.uuid4().hex
        with self.db:
            self.db.execute('INSERT INTO gf_imports(id,payload,created) VALUES (?,?,?)', (batch, json.dumps(rows, ensure_ascii=False), stamp()))
        return {'batch': batch, 'headers': headers, 'mapping': mapping, 'rows': rows}

    def import_commit(self, batch):
        try:
            self.db.execute('BEGIN IMMEDIATE')
            record = self.db.execute('SELECT * FROM gf_imports WHERE id=?', (batch,)).fetchone()
            if not record:
                raise ValueError('Prévia não encontrada. Analise o arquivo novamente.')
            if record['status'] == 'done':
                self.db.commit()
                return json.loads(record['result'])
            result = {'created': 0, 'skipped': 0, 'ids': []}
            for item in json.loads(record['payload']):
                if item['status'] != 'ready' or self.duplicate(item['row']):
                    result['skipped'] += 1
                    continue
                result['ids'].append(self.insert_profile(item['row']))
                result['created'] += 1
            # Concluída, a prévia não serve mais: não guarda cópia dos dados pessoais do CSV.
            self.db.execute("UPDATE gf_imports SET status='done',result=?,payload='[]' WHERE id=?", (json.dumps(result), batch))
            self.db.commit()
            return result
        except Exception:
            self.db.rollback()
            raise

    def calendar(self):
        return GoogleCalendar(self.credentials)

    def validate_slot(self, dt, config, lid=None):
        Store.validate_slot(self, dt, config, lid)
        if self.credentials.ready('google'):
            if self._busy_cache is None:
                current = self.db.execute('SELECT c.event_id FROM gf_calendar c JOIN meetings m ON m.id=c.meeting_id WHERE m.lead_id=? AND m.active=1', (lid or -1,)).fetchone()
                busy = self.calendar().busy(dt, dt + timedelta(minutes=30), current['event_id'] if current else '')
            else:
                busy = self._busy_cache
            if any(start < dt + timedelta(minutes=30) and end > dt for start, end in busy):
                raise ValueError('Este horário está ocupado no Google Calendar.')

    def slots(self, config, lid):
        try:
            if self.credentials.ready('google'):
                current = self.db.execute('SELECT c.event_id FROM gf_calendar c JOIN meetings m ON m.id=c.meeting_id WHERE m.lead_id=? AND m.active=1', (lid,)).fetchone()
                self._busy_cache = self.calendar().busy(now(), now() + timedelta(days=16), current['event_id'] if current else '')
            return Store.slots(self, config, lid)
        finally:
            self._busy_cache = None

    def reserve(self, lid, value, config, source='test', attendee='', authorization=None, on_reserved=None):
        # External availability is read before the SQLite transaction, then local conflicts are rechecked inside it.
        if authorization: authorization()
        dt = datetime.fromisoformat(value)
        same = self.db.execute('SELECT id FROM meetings WHERE lead_id=? AND active=1 AND start=?', (lid, value)).fetchone()
        if same:
            link = self.db.execute('SELECT * FROM gf_calendar WHERE meeting_id=?', (same['id'],)).fetchone()
            if source != 'real' or (link and link['status'] != 'local_test'):
                if authorization: authorization()
                if source == 'real' and link and link['attendee'] != attendee:
                    with self.db:
                        self.db.execute("UPDATE gf_calendar SET attendee=?,status='pending',updated=? WHERE meeting_id=?", (attendee, stamp(), same['id']))
                if on_reserved:
                    with self.db: on_reserved(same['id'])
                return
        self.validate_slot(dt, config, lid)
        try:
            self.db.execute('BEGIN IMMEDIATE')
            if authorization: authorization()
            Store.validate_slot(self, dt, config, lid)
            self.db.execute("UPDATE gf_calendar SET operation='cancel',status='pending',updated=? WHERE status<>'local_test' AND meeting_id IN (SELECT id FROM meetings WHERE lead_id=? AND active=1)", (stamp(), lid))
            self.db.execute('UPDATE meetings SET active=0 WHERE lead_id=?', (lid,))
            meeting = self.db.execute('INSERT INTO meetings(lead_id,start,end) VALUES (?,?,?)', (lid, value, (dt + timedelta(minutes=30)).isoformat())).lastrowid
            self.db.execute('INSERT INTO gf_calendar(meeting_id,event_id,attendee,updated,calendar_id,status) VALUES (?,?,?,?,?,?)',
                            (meeting, 'gf' + uuid.uuid4().hex, attendee, stamp(), self.credentials.get('GF_GOOGLE_CALENDAR_ID', 'primary') if self.credentials.ready('google') else '', 'pending' if source=='real' else 'local_test'))
            if hasattr(self,'google_user_id'):
                self.db.execute('UPDATE gf_calendar SET google_user_id=? WHERE meeting_id=?',(self.google_user_id,meeting))
            self.db.execute("UPDATE leads SET phase='booked',proposed=?,followup='',updated=? WHERE id=?", (value, stamp(), lid))
            if on_reserved: on_reserved(meeting)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        self.event(lid, 'meeting_booked', source)

    def cancel_meetings(self, lid):
        with self.db:
            self.db.execute("UPDATE gf_calendar SET operation='cancel',status='pending',updated=? WHERE status<>'local_test' AND meeting_id IN (SELECT id FROM meetings WHERE lead_id=? AND active=1)", (stamp(), lid))
            self.db.execute('UPDATE meetings SET active=0 WHERE lead_id=?', (lid,))
        self.event(lid, 'meeting_cancelled', 'real')

    def sync_calendar(self, lead_id=None, authorization=None):
        if not self.credentials.ready('google'):
            raise ValueError('Configure a autorização Google antes de sincronizar.')
        count, errors = 0, []
        installation = self.db.execute("SELECT value FROM gf_system WHERE key='installation'").fetchone()[0]
        current_calendar = self.credentials.get('GF_GOOGLE_CALENDAR_ID', 'primary')
        rows = self.db.execute("SELECT c.*,m.lead_id,m.start,m.end FROM gf_calendar c JOIN meetings m ON m.id=c.meeting_id WHERE c.status IN ('pending','error') ORDER BY CASE c.operation WHEN 'cancel' THEN 0 ELSE 1 END,c.meeting_id").fetchall()
        for record in rows:
            row = dict(record)
            if lead_id is not None and row['lead_id']!=lead_id: continue
            if hasattr(self,'google_user_id') and row['google_user_id']!=self.google_user_id: continue
            try:
                if row['calendar_id'] and row['calendar_id'] != current_calendar:
                    raise ValueError('A reserva pertence a outra agenda. Reconecte a agenda original antes de sincronizar.')
                if row['operation'] != 'cancel':
                    self.validate_slot(datetime.fromisoformat(row['start']), self.config(), row['lead_id'])
                if row['operation']!='cancel' and self.lead(row['lead_id'])['blocked']:
                    raise ValueError('Contato bloqueado. Nenhum novo convite será enviado.')
                if authorization: authorization()
                result = self.calendar().sync(row, self.lead(row['lead_id']), installation)
                with self.db:
                    self.db.execute("UPDATE gf_calendar SET status='synced',error='',link=?,updated=?,calendar_id=? WHERE meeting_id=?",
                                    (result.get('htmlLink', ''), stamp(), current_calendar, row['meeting_id']))
                count += 1
            except ValueError as exc:
                errors.append(str(exc))
                with self.db:
                    self.db.execute("UPDATE gf_calendar SET status='error',error=?,updated=? WHERE meeting_id=?", (str(exc), stamp(), row['meeting_id']))
        return {'synced': count, 'errors': errors}

    def summary(self, lid):
        info = self.profile(lid)
        original = Store.summary(self, lid).split('Sem sincronização externa;')[0]
        status = self.db.execute('SELECT status,error FROM gf_calendar WHERE meeting_id IN (SELECT id FROM meetings WHERE lead_id=? AND active=1)', (lid,)).fetchone()
        return original + f"\nOBJETIVO RELATADO\n{info['goal'] or 'Não informado'}\nPRAZO RELATADO\n{info['timing'] or 'Não informado'}\nAGENDA EXTERNA\n" + (status['status'] if status else 'Sem sincronização registrada')

    def reconcile_calendar(self):
        if not self.credentials.ready('google'):
            raise ValueError('Configure a autorização Google antes de reconciliar.')
        updated, errors = 0, []
        rows = self.db.execute("SELECT c.*,m.lead_id,m.start,m.end FROM gf_calendar c JOIN meetings m ON m.id=c.meeting_id WHERE m.active=1 AND c.status='synced' AND c.operation='upsert'").fetchall()
        calendar_id = self.credentials.get('GF_GOOGLE_CALENDAR_ID', 'primary')
        for row in rows:
            if hasattr(self,'google_user_id') and row['google_user_id']!=self.google_user_id: continue
            if row['calendar_id'] != calendar_id:
                continue
            try:
                try:
                    remote = self.calendar().request('/events/' + row['event_id'])
                except RemoteError as exc:
                    if exc.status not in (404, 410):
                        raise
                    remote = {'status': 'cancelled'}
                if remote.get('status') == 'cancelled':
                    with self.db:
                        self.db.execute('UPDATE meetings SET active=0 WHERE id=?', (row['meeting_id'],))
                        self.db.execute("UPDATE gf_calendar SET status='remote_cancelled',updated=? WHERE meeting_id=?", (stamp(), row['meeting_id']))
                    store_lead = self.lead(row['lead_id'])
                    self.update(row['lead_id'], phase='stopped' if store_lead['blocked'] else 'invite', proposed='', offered='[]')
                    self.event(row['lead_id'], 'meeting_cancelled', 'real')
                    updated += 1
                    continue
                def local(part):
                    if 'dateTime' not in part:
                        raise ValueError('O evento foi convertido em dia inteiro. Ajuste o horário no Google antes de reconciliar.')
                    return datetime.fromisoformat(part['dateTime'].replace('Z', '+00:00')).astimezone(TZ).replace(tzinfo=None)
                start, end = local(remote['start']), local(remote['end'])
                if start.isoformat() == row['start'] and end.isoformat() == row['end']:
                    continue
                if end - start != timedelta(minutes=30):
                    raise ValueError('O evento externo deixou de ter 30 minutos. Ajuste a duração no Google.')
                Store.validate_slot(self, start, self.config(), row['lead_id'])
                with self.db:
                    self.db.execute('UPDATE meetings SET start=?,end=? WHERE id=?', (start.isoformat(), end.isoformat(), row['meeting_id']))
                self.update(row['lead_id'], proposed=start.isoformat())
                updated += 1
            except (ValueError, KeyError) as exc:
                errors.append(str(exc))
        return {'updated': updated, 'errors': errors}

    def snapshot(self, ids=None):
        scope = None if ids is None else json.dumps(sorted(ids))  # carteira do vendedor, filtrada antes do LIMIT
        model = self.db.execute('SELECT id,created,evaluation FROM gf_models ORDER BY id DESC LIMIT 1').fetchone()
        return {'profiles': {str(r['lead_id']): dict(r) for r in self.db.execute('SELECT * FROM gf_profiles')},
                'real_lead_ids': [r[0] for r in self.db.execute("SELECT lead_id FROM gf_ready UNION SELECT lead_id FROM gf_mail WHERE direction='in' OR status IN ('sent','unknown','sending')")],
                'mail': [dict(r) for r in self.db.execute('SELECT id,lead_id,direction,recipient,subject,body,mode,status,error,external_id,created,updated FROM gf_mail WHERE ?1 IS NULL OR lead_id IN (SELECT value FROM json_each(?1)) ORDER BY created DESC,id DESC LIMIT 300', (scope,))],
                'calendar': [dict(r) for r in self.db.execute('SELECT * FROM gf_calendar WHERE ?1 IS NULL OR meeting_id IN (SELECT id FROM meetings WHERE lead_id IN (SELECT value FROM json_each(?1))) ORDER BY meeting_id DESC LIMIT 500', (scope,))],
                'knowledge': [dict(r) for r in self.db.execute('SELECT * FROM gf_knowledge WHERE active=1')],
                'examples': [dict(r) for r in self.db.execute('SELECT * FROM gf_examples ORDER BY id DESC LIMIT 200')],
                'model': dict(model) if model else None, 'connections': self.credentials.public()}

    def metrics(self, start, end, source='', lead_ids=None):
        try:
            lower = datetime.fromisoformat(start).date().isoformat()
            upper = (datetime.fromisoformat(end).date() + timedelta(days=1)).isoformat()
            if lower >= upper:
                raise ValueError()
        except ValueError:
            raise ValueError('Informe um período de datas válido.') from None
        params = [lower, upper]
        # O resultado do perfil vem no mesmo SELECT (antes: uma consulta por evento "won").
        sql = ("SELECT e.*,COALESCE(p.outcome,'open') AS outcome FROM gf_events e LEFT JOIN gf_profiles p ON p.lead_id=e.lead_id "
               "WHERE (e.mode='real' OR (e.mode='manual' AND e.kind IN ('won','qualified'))) AND e.created>=? AND e.created<?")
        if source:
            sql += ' AND e.acquisition=?'
            params.append(source)
        rows = [dict(r) for r in self.db.execute(sql, params) if (lead_ids is None or r['lead_id'] in lead_ids) and (r['kind']!='won' or r['outcome']=='won')]
        counts = {kind: len({r['lead_id'] for r in rows if r['kind'] == kind}) for kind in ('sent', 'received', 'qualified', 'meeting_booked', 'won')}
        first = {}
        for row in rows:
            if row['kind'] == 'sent':
                key = (row['created'], row['id'])
                first[row['lead_id']] = min(key, first.get(row['lead_id'], key))
        cohort = {kind: len({r['lead_id'] for r in rows if r['kind'] == kind and r['lead_id'] in first and (r['created'],r['id']) >= first[r['lead_id']]}) for kind in ('received', 'qualified', 'meeting_booked', 'won')}
        daily = {}
        for row in rows:
            day = row['created'][:10]
            daily.setdefault(day, {'sent': 0, 'received': 0})
            if row['kind'] in ('sent', 'received'):
                daily[day][row['kind']] += 1
        whatsapp_failures=0
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wa_sends'").fetchone():
            whatsapp_failures=sum(1 for r in self.db.execute("SELECT w.lead_id,COALESCE(NULLIF(p.source,''),l.origin) acquisition FROM wa_sends w JOIN leads l ON l.id=w.lead_id LEFT JOIN gf_profiles p ON p.lead_id=l.id WHERE w.purpose='operational' AND w.status IN ('failed','unknown') AND w.created>=? AND w.created<?",(lower,upper)) if (lead_ids is None or r['lead_id'] in lead_ids) and (not source or r['acquisition']==source))
        return {'counts': counts, 'cohort': cohort, 'approached': len(first), 'daily': daily,
                'sources': sorted({r['acquisition'] for r in self.db.execute("SELECT lead_id,acquisition FROM gf_events WHERE mode='real' OR (mode='manual' AND kind IN ('won','qualified'))") if lead_ids is None or r['lead_id'] in lead_ids}),
                'failures': whatsapp_failures + sum(1 for r in self.db.execute("SELECT m.lead_id,COALESCE(NULLIF(p.source,''),l.origin) acquisition FROM gf_mail m JOIN leads l ON l.id=m.lead_id LEFT JOIN gf_profiles p ON p.lead_id=l.id WHERE m.direction='out' AND m.status IN ('failed','unknown') AND m.created>=? AND m.created<?",(lower,upper)) if (lead_ids is None or r['lead_id'] in lead_ids) and (not source or r['acquisition']==source))}


class CommercialService:
    def __init__(self):
        self.key = ''
        self.lock = threading.Lock()

    def execute(self, store, data):
        SESSION_KEY = self.key
        cfg = store.config()
        action = data.get('action')
        if action in ('profile','block','cadence_save','cadence_assign','cadence_next','cadence_cancel'):
            return (store.workspace_action(data))
        if action == 'config':
            for k in DEFAULTS:
                if k in data:
                    cfg[k] = str(data[k]).strip()
            for k in ('daily_limit', 'start', 'end'):
                cfg[k] = int(cfg[k])
            if cfg['provider'] not in ('França IA', 'Regras (teste)', 'OpenAI', 'Ollama local') or not 0 <= cfg['start'] < cfg['end'] <= 24 or not 1 <= cfg['daily_limit'] <= 10000:
                raise ValueError('Confira o motor, o limite e as horas de atendimento.')
            if any(not cfg[k] or len(cfg[k]) > 10000 for k in ('outbound','inbound','question','invite','knowledge','openai_model')):
                raise ValueError('Preencha os textos e o modelo, com até 10.000 caracteres por campo.')
            if any(not cfg[k] or len(cfg[k]) > 100 for k in ('company','owner')):
                raise ValueError('Preencha o nome da empresa e do responsável, com até 100 caracteres.')
            store.save_config(cfg)
            if data.get('key', '').strip():
                self.key = data['key'].strip()
            return ({'ok': True})
        if action == 'create':
            # Mesmas regras do cadastro completo: tamanho, contato reconhecível e duplicidade normalizada.
            row = store.validate_profile({k: data.get(k, '') for k in ('name', 'company', 'contact', 'origin', 'target')})
            if store.duplicate(row):
                raise sqlite3.IntegrityError('Contato duplicado.')  # a rota responde 409, como o índice único
            lid = store.create(row['name'], row['company'], row['contact'], origin=row['origin'], target=row['target'])
            return ({'id': lid})
        lid = int(data.get('id', 0))
        lead = store.lead(lid)
        if not lead:
            raise ValueError('Selecione um contato válido.')
        if action == 'notes':
            value = str(data.get('followup', ''))
            if value:
                from datetime import datetime
                dt = datetime.fromisoformat(value)
                # Retorno já salvo e não alterado: vencido não impede salvar as notas.
                unchanged = bool(lead['followup']) and dt == datetime.fromisoformat(lead['followup'])
                if not unchanged and (dt <= now() or lead['blocked']):
                    raise ValueError('O retorno deve ser futuro e o contato deve estar disponível.')
                value = lead['followup'] if unchanged else dt.isoformat()
            store.update(lid, notes=str(data.get('notes',''))[:20000], followup=value)
        elif action == 'pause':
            if lead['blocked']:
                raise ValueError('Este contato pediu para não ser contatado.')
            fields = {'paused': 0 if lead['paused'] else 1}
            if lead['phase'] == 'paused' and lead['paused']:
                fields['phase'] = 'invite' if lead['need'] else 'need'
            store.update(lid, **fields)
        elif action == 'cancel':
            with store.db:
                result = store.db.execute('UPDATE meetings SET active=0 WHERE id=? AND lead_id=? AND active=1', (int(data['meeting']),lid))
            if not result.rowcount:
                raise ValueError('Reserva não encontrada.')
            store.update(lid, phase='stopped' if lead['blocked'] else 'invite', proposed='', offered='[]')
            store.message(lid,'human','Reserva cancelada no painel local. Sem envio externo.','Operação interna')
        elif action in ('send', 'retry'):
            if lead['blocked']:
                raise ValueError('Contato bloqueado após recusa.')
            manual = bool(data.get('manual')) and action == 'send'
            if lead['paused'] and not manual:
                raise ValueError('A SDR está pausada. Retome ou responda manualmente.')
            messages = [m for m in store.messages(lid) if m['role'] != 'error']
            if action == 'send':
                text = str(data.get('text', '')).strip()
                if not 0 < len(text) <= 4000:
                    raise ValueError('Envie de 1 a 4.000 caracteres.')
                if messages and messages[-1]['role'] == 'user' and not manual:
                    raise ValueError('Há uma mensagem pendente. Clique em Tentar resposta pendente.')
                store.message(lid, 'human' if manual else 'user', text, 'Manual' if manual else 'Teste web')
            elif not messages or messages[-1]['role'] != 'user':
                raise ValueError('Não há mensagem pendente de resposta.')
            if manual:
                store.update(lid, paused=1)
            else:
                messages = store.messages(lid)
                text = next(m['text'] for m in reversed(messages) if m['role'] == 'user')
                fast = Provider.rules(text, lead['phase'], cfg)
                local = fast['intent'] in ('stop','human') or lead['phase'] in ('schedule','confirm','booked')
                uid = None
                try:
                    if cfg['provider'] != 'Regras (teste)' and not local:
                        uid = store.start_usage(cfg)
                    result, tokens = (fast,0) if local else Provider.interpret(cfg,SESSION_KEY or os.getenv('OPENAI_API_KEY',''),lead,messages)
                    answer = apply_turn(store,lid,text,result,cfg)
                    store.message(lid,'assistant',answer,'Validação local' if local else cfg['provider'])
                    if uid:
                        with store.db:
                            store.db.execute("UPDATE usage SET status='ok',tokens=? WHERE id=?",(tokens,uid))
                except Exception as exc:
                    error = str(exc) if isinstance(exc, ValueError) else 'Falha ao processar a resposta. Confira a configuração e tente novamente.'
                    store.message(lid,'error',error)
                    if uid:
                        with store.db:
                            store.db.execute("UPDATE usage SET status='erro' WHERE id=?",(uid,))
                    raise ValueError(error) from None
        else:
            raise ValueError('Ação não reconhecida.')
        return {'ok': True}


class GrowthService(CommercialService):
    def execute(self, store, data):
        action = data.get('action', '')
        if not isinstance(action, str):
            raise ValueError('Ação inválida.')
        if action.startswith('gf_'):
            return self.feature(store, data)
        if action in ('send', 'retry') and (store.db.execute("SELECT 1 FROM gf_mail WHERE lead_id=? AND (direction='in' OR status IN ('sent','unknown','sending')) LIMIT 1", (int(data.get('id', 0)),)).fetchone() or store.db.execute('SELECT 1 FROM gf_ready WHERE lead_id=?',(int(data.get('id',0)),)).fetchone()):
            raise ValueError('Este contato possui atividade real de e-mail. Continue na tela Integrações; o simulador fica separado da operação real.')
        if action == 'block':
            result = super().execute(store, data)
            store.stop_contact(int(data['id']))
            return result
        if action == 'cancel':
            lid = int(data.get('id', 0))
            meeting = store.db.execute('SELECT id FROM meetings WHERE id=? AND lead_id=? AND active=1', (int(data.get('meeting', 0)), lid)).fetchone()
            if not meeting:
                raise ValueError('Reserva não encontrada.')
            store.cancel_meetings(lid)
            store.update(lid, phase='invite', proposed='', offered='[]')
            return {'ok': True}
        if action in ('send', 'retry') and store.config()['provider'] == 'França IA' and not data.get('manual'):
            lid = int(data.get('id', 0))
            lead = store.lead(lid)
            if not lead or lead['paused'] or lead['blocked']:
                raise ValueError('Selecione um contato disponível e retome a SDR.')
            messages = store.messages(lid)
            usable = [m for m in messages if m['role'] != 'error']
            if action == 'send':
                text = str(data.get('text', '')).strip()
                if not 0 < len(text) <= 4000:
                    raise ValueError('Envie de 1 a 4.000 caracteres.')
                if usable and usable[-1]['role'] == 'user':
                    raise ValueError('Há uma resposta pendente. Tente novamente antes de enviar outra mensagem.')
                store.message(lid, 'user', text, 'Teste web')
            else:
                if not usable or usable[-1]['role'] != 'user':
                    raise ValueError('Não há mensagem pendente.')
                text = usable[-1]['text']
            result = ai.plan(store, lid, text)
            ai.apply_plan(store, lid, result, 'test')
            store.message(lid, 'assistant', result['answer'], 'França IA · teste local')
            return {'ok': True}
        return super().execute(store, data)

    def feature(self, store, data):
        action = data['action']
        if action == 'gf_import_preview':
            return store.import_preview(data)
        if action == 'gf_import_commit':
            return store.import_commit(str(data.get('batch', '')))
        if action == 'gf_profile':
            row = store.validate_profile(data)
            lid = int(data.get('id') or 0)
            if lid and not store.lead(lid):
                raise ValueError('Contato não encontrado.')
            duplicate = store.duplicate(row, lid)
            if duplicate:
                viewer = getattr(store, 'viewer', None)  # quem pediu (painel); o ID de outra carteira não é revelado
                if viewer and viewer['role'] != 'manager' and duplicate not in store.visible_ids(viewer):
                    raise ValueError('Contato duplicado na base.')
                raise ValueError(f'Contato duplicado. Já existe no cadastro {duplicate}.')
            if not lid:
                with store.db:
                    lid = store.insert_profile(row)
            else:
                store.update(lid, **{k: row[k] for k in ('name', 'company', 'origin', 'target')}, contact=row['contact'] or row['email'], contact_key=contact_key(row['contact'] or row['email']))
                store.save_profile(lid, {k: row[k] for k in ('email', 'segment', 'source')})
                with store.db:
                    store.db.execute('INSERT OR REPLACE INTO lead_meta VALUES (?,?,?)', (lid, row['tags'], row['owner']))
            return {'id': lid}
        if action == 'gf_metrics':
            return store.metrics(str(data.get('start', '')), str(data.get('end', '')), str(data.get('source', '')))
        if action == 'gf_outcome':
            lid = int(data.get('id', 0))
            outcome = data.get('outcome')
            if not store.lead(lid) or outcome not in ('open', 'won', 'lost'):
                raise ValueError('Contato ou resultado inválido.')
            previous = store.profile(lid)['outcome']
            values = {'outcome': outcome}
            if 'reason' in data:
                values['reason'] = str(data['reason']).strip()[:1000]
            if outcome == 'lost' and len(values.get('reason', '')) < 3:
                raise ValueError('Informe o motivo da perda (mínimo de 3 caracteres).')
            store.save_profile(lid, values)
            if outcome != previous:
                store.event(lid, outcome, 'real')
            return {'ok': True}
        if action == 'gf_ai_test':
            text = str(data.get('text', '')).strip()[:4000]
            if not text:
                raise ValueError('Informe uma mensagem para testar.')
            result = ai.classify(store, text)
            result['answer'], result['knowledge_id'] = ai.approved_answer(store, text)
            return result
        if action == 'gf_example':
            text, label = str(data.get('text', '')).strip(), data.get('label')
            if not 2 <= len(text) <= 4000 or label not in ai.INTENTS:
                raise ValueError('Informe um exemplo e uma intenção válida.')
            with store.db:
                store.db.execute('DELETE FROM gf_examples WHERE text=?', (text,))
                store.db.execute('INSERT OR IGNORE INTO gf_examples(text,label) VALUES (?,?)', (text, label))
            return {'ok': True}
        if action == 'gf_train':
            examples = [(text, label) for label, texts in ai.SEEDS.items() for text in texts]
            corrected = {r['text']: r['label'] for r in store.db.execute('SELECT * FROM gf_examples')}
            examples = [(text, label) for text, label in examples if text not in corrected] + list(corrected.items())
            model = ai.IntentModel(examples)
            evaluation = [{'text': text, 'expected': label, **model.predict(text)} for text, label in ai.EVALUATION]
            with store.db:
                version = store.db.execute('INSERT INTO gf_models(examples,created,evaluation) VALUES (?,?,?)', (json.dumps(examples, ensure_ascii=False), stamp(), json.dumps(evaluation, ensure_ascii=False))).lastrowid
            return {'version': version, 'examples': len(examples), 'evaluation': evaluation}
        if action == 'gf_knowledge':
            if data.get('remove'):
                with store.db:
                    store.db.execute('UPDATE gf_knowledge SET active=0 WHERE id=?', (int(data['remove']),))
            else:
                question, answer = str(data.get('question', '')).strip(), str(data.get('answer', '')).strip()
                if not question or not answer or len(question) > 1000 or len(answer) > 3000:
                    raise ValueError('Informe a pergunta (até 1.000 caracteres) e a resposta aprovada (até 3.000).')
                with store.db:
                    store.db.execute('INSERT INTO gf_knowledge(question,answer) VALUES (?,?)', (question, answer))
            return {'ok': True}
        if action == 'gf_google_config':
            store.credentials.configure_google(data)
            return {'ok':True}
        if action == 'gf_google_forget':
            store.credentials.forget_google()
            return {'ok':True}
        if action == 'gf_credentials':
            store.credentials.configure(data)
            return {'ok': True}
        if action == 'gf_forget':
            store.credentials.forget()
            return {'ok': True}
        if action == 'gf_google_authorize':
            return {'url': store.credentials.authorization_url()}
        if action == 'gf_automation':
            enabled = data.get('enabled')
            limit = int(data.get('limit',40))
            calendar = bool(data.get('calendar'))
            if not isinstance(enabled,bool) or not 1<=limit<=500:
                raise ValueError('Informe o modo de atendimento e um limite diário de 1 a 500 tentativas.')
            if enabled and not all(store.credentials.ready(kind) and kind in store.credentials.checked for kind in ('smtp','imap')):
                raise ValueError('Teste e autentique SMTP e IMAP antes de ativar as respostas automáticas.')
            if enabled and calendar and not (store.credentials.ready('google') and 'google' in store.credentials.checked):
                raise ValueError('Teste a agenda Google antes de ativar a sincronização automática.')
            store.credentials.automation.update(enabled=enabled,limit=limit,calendar=calendar,last_error='')
            return {'ok': True}
        if action == 'gf_ai_export':
            return {'engine': 'França IA / Naive Bayes', 'examples': ai.dataset(store),
                    'knowledge': store.snapshot()['knowledge'], 'intents': ai.INTENTS}
        if action == 'gf_connection_test':
            kind = data.get('kind')
            try:
                if kind == 'smtp':
                    connection = Mail(store.credentials).smtp()
                    connection.noop()
                    connection.close()
                elif kind == 'imap':
                    connection = Mail(store.credentials).imap()
                    connection.logout()
                elif kind == 'google':
                    store.calendar().request()
                else:
                    raise ValueError('Conexão inválida.')
            except Exception:
                raise ValueError('Não foi possível autenticar ou testar essa conexão. Confira as credenciais e o acesso à rede.') from None
            store.credentials.checked[kind] = stamp()
            return {'ok': True}
        if action == 'gf_mail_poll':
            return self.poll(store)
        if action == 'gf_start_real':
            lid = int(data.get('id', 0))
            lead = store.lead(lid)
            if not lead or lead['blocked']:
                raise ValueError('Selecione um contato disponível.')
            if store.db.execute('SELECT 1 FROM gf_ready WHERE lead_id=?',(lid,)).fetchone() or store.db.execute("SELECT 1 FROM gf_mail WHERE lead_id=? AND direction='out' AND status IN ('sent','unknown','sending') LIMIT 1", (lid,)).fetchone():
                return {'ok': True}
            if store.db.execute("SELECT 1 FROM gf_calendar c JOIN meetings m ON m.id=c.meeting_id WHERE m.lead_id=? AND m.active=1 AND c.status<>'local_test'", (lid,)).fetchone():
                raise ValueError('Este contato tem uma reserva operacional. Continue manualmente para preservar a agenda.')
            with store.db:
                store.db.execute('INSERT OR IGNORE INTO gf_ready VALUES (?)', (lid,))
                store.db.execute("UPDATE meetings SET active=0 WHERE lead_id=? AND id NOT IN (SELECT meeting_id FROM gf_calendar WHERE status<>'local_test')", (lid,))
                store.db.execute("UPDATE gf_calendar SET status='cancelled_test' WHERE meeting_id IN (SELECT id FROM meetings WHERE lead_id=? AND active=0) AND status='local_test'", (lid,))
                store.db.execute("UPDATE gf_mail SET status='cancelled',updated=? WHERE lead_id=? AND status IN ('draft','failed')", (stamp(),lid))
            store.update(lid, phase='opening' if lead['origin']=='Outbound' else 'need', need='', offered='[]', proposed='', paused=0)
            store.save_profile(lid, {'goal':'','timing':'','qualified':0})
            return {'ok': True}
        if action == 'gf_mail_draft':
            return self.draft(store, data)
        if action == 'gf_mail_send':
            return self.dispatch(store, str(data.get('mail', '')), bool(data.get('confirmed')))
        if action == 'gf_mail_cancel':
            with store.db:
                store.db.execute("UPDATE gf_mail SET status='cancelled',updated=? WHERE id=? AND status IN ('draft','failed') AND applied=0", (stamp(), str(data.get('mail', ''))))
            return {'ok': True}
        if action == 'gf_mail_reconcile':
            row = store.db.execute("SELECT * FROM gf_mail WHERE id=? AND status='unknown'", (str(data.get('mail', '')),)).fetchone()
            if not row or data.get('resolution') not in ('sent', 'failed'):
                raise ValueError('Selecione um envio incerto e o resultado conferido na caixa de e-mail.')
            status = data['resolution']
            if status == 'sent':
                self.sent(store, dict(row))
            else:
                with store.db:
                    store.db.execute("UPDATE gf_mail SET status='failed',error='Conferido manualmente: não enviado',updated=? WHERE id=?", (stamp(), row['id']))
            return {'ok': True}
        if action == 'gf_slots':
            lid = int(data.get('id', 0))
            if not store.lead(lid):
                raise ValueError('Contato inválido.')
            return {'slots': store.slots(store.config(), lid)}
        if action == 'gf_book':
            lid = int(data.get('id', 0))
            lead = store.lead(lid)
            if not lead or lead['blocked']:
                raise ValueError('Selecione um contato disponível.')
            attendee = str(data.get('attendee', '')).strip()
            if attendee:
                attendee = email_address(attendee)
            value = datetime.fromisoformat(str(data.get('start', ''))).replace(second=0, microsecond=0).isoformat()
            store.reserve(lid, value, store.config(), source='real', attendee=attendee)
            return {'ok': True}
        if action == 'gf_sync':
            return store.sync_calendar()
        if action == 'gf_calendar_read':
            return store.reconcile_calendar()
        raise ValueError('Operação comercial não reconhecida.')

    def draft(self, store, data):
        lid = int(data.get('id', 0))
        lead = store.lead(lid)
        if not lead or lead['blocked']:
            raise ValueError('Contato indisponível para envio.')
        recipient = store.profile(lid)['email'] or (lead['contact'] if '@' in lead['contact'] else '')
        recipient = email_address(recipient)
        mode = data.get('mode', 'manual')
        if mode == 'ai' and not store.db.execute('SELECT 1 FROM gf_ready WHERE lead_id=?',(lid,)).fetchone() and store.db.execute("SELECT 1 FROM messages WHERE lead_id=? AND provider IN ('Teste web','França IA · teste local') LIMIT 1",(lid,)).fetchone():
            raise ValueError('Este contato foi usado no simulador. Clique em Usar contato na operação real antes de preparar uma resposta da IA.')
        inbound = store.db.execute("SELECT * FROM gf_mail WHERE lead_id=? AND direction='in' ORDER BY created DESC,rowid DESC LIMIT 1", (lid,)).fetchone()
        basis = inbound['id'] if inbound else ''
        pending = store.db.execute("SELECT id FROM gf_mail WHERE lead_id=? AND direction='out' AND status IN ('draft','failed','unknown','sending')", (lid,)).fetchone()
        if pending:
            raise ValueError('Há um envio pendente ou incerto para este contato. Envie, cancele ou reconcilie antes de criar outro.')
        result = {}
        if mode == 'ai':
            if not inbound:
                # Primeiro e-mail sem mensagem recebida é sempre abordagem: o texto de recepção ("Obrigada pelo contato")
                # só faz sentido como resposta.
                body = store.config()['outbound']
            else:
                if store.db.execute("SELECT id FROM gf_mail WHERE based_on=? AND direction='out' AND status='sent'", (basis,)).fetchone():
                    raise ValueError('A França IA já respondeu esta mensagem.')
                result = ai.plan(store, lid, inbound['body'])
                body = result['answer']
                if lead['origin']=='Inbound' and not store.db.execute("SELECT 1 FROM gf_mail WHERE lead_id=? AND direction='out' AND status='sent'", (lid,)).fetchone():
                    body = 'Olá! Sou a assistente virtual da empresa ' + store.config()['company'] + '. ' + body
        elif mode == 'manual':
            body = str(data.get('body', '')).strip()
        else:
            raise ValueError('Tipo de rascunho inválido.')
        subject = str(data.get('subject', '')).strip() or ('Re: ' + inbound['subject'] if inbound else store.config()['company'] + ' · Conversa comercial')
        if not body or len(body) > 16000 or len(subject) > 200 or '\r' in subject or '\n' in subject:
            raise ValueError('Confira o assunto e a mensagem do rascunho.')
        mid = uuid.uuid4().hex
        domain = store.credentials.get('GF_MAIL_FROM', 'grupo@example.invalid').split('@')[-1]
        external = '<' + mid + '@' + domain + '>'
        with store.db:
            store.db.execute('''INSERT INTO gf_mail(id,lead_id,direction,recipient,subject,body,mode,status,external_id,reply_to,based_on,plan,created,updated)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (mid, lid, 'out', recipient, subject, body, mode, 'draft', external,
              inbound['external_id'] if inbound else '', basis, json.dumps(result, ensure_ascii=False), stamp(), stamp()))
        return {'id': mid}

    def sent(self, store, row):
        # Finalize state, message and counters atomically after SMTP acceptance.
        lid = row['lead_id']
        with store.db:
            record = store.db.execute('SELECT applied FROM gf_mail WHERE id=?', (row['id'],)).fetchone()
            if record['applied']:
                store.db.execute("UPDATE gf_mail SET status='sent',updated=? WHERE id=? AND status='sending'", (stamp(), row['id']))
                return
            result = json.loads(row['plan'])
            current_lead = store.lead(lid)
            latest = store.db.execute("SELECT id FROM gf_mail WHERE lead_id=? AND direction='in' ORDER BY created DESC,rowid DESC LIMIT 1", (lid,)).fetchone()
            if current_lead['blocked'] or (latest['id'] if latest else '') != row['based_on']:
                result = {}
            changes = dict(result.get('changes', {}))
            info = store.profile(lid)
            acquisition = info['source'] or store.lead(lid)['origin']
            def emit(kind):
                store.db.execute('INSERT INTO gf_events(lead_id,kind,mode,acquisition,created) VALUES (?,?,?,?,?)', (lid, kind, 'real', acquisition, stamp()))
            if result.get('cancel'):
                store.db.execute("UPDATE gf_calendar SET operation='cancel',status='pending',updated=? WHERE status<>'local_test' AND meeting_id IN (SELECT id FROM meetings WHERE lead_id=? AND active=1)", (stamp(), lid))
                store.db.execute('UPDATE meetings SET active=0 WHERE lead_id=?', (lid,))
                emit('meeting_cancelled')
            fields = dict(result.get('profile', {}))
            if result.get('qualified'):
                fields['qualified'] = 1
                emit('qualified')
            if not set(fields) <= {'goal','timing','qualified'} or not set(changes) <= {
                    'blocked','paused','phase','followup','offered','proposed','need'}:
                raise ValueError('Plano de resposta contém campos não permitidos.')
            if fields:
                store.db.execute('INSERT OR IGNORE INTO gf_profiles(lead_id) VALUES (?)', (lid,))
                store.db.execute('UPDATE gf_profiles SET ' + ','.join(key + '=?' for key in fields) + ' WHERE lead_id=?', [*fields.values(), lid])  # noqa: S608
            if row['mode'] == 'manual':
                changes['paused'] = 1
            changes['updated'] = stamp()
            store.db.execute('UPDATE leads SET ' + ','.join(key + '=?' for key in changes) + ' WHERE id=?', [*changes.values(), lid])  # noqa: S608
            store.db.execute('INSERT INTO messages(lead_id,role,text,created,provider) VALUES (?,?,?,?,?)',
                             (lid, 'human' if row['mode'] == 'manual' else 'assistant', row['body'], stamp(), 'E-mail · aceito pelo SMTP'))
            emit('sent')
            store.db.execute("UPDATE gf_mail SET status='sent',applied=1,error='',updated=? WHERE id=?", (stamp(), row['id']))

    def dispatch(self, store, mid, confirmed):
        if not confirmed:
            raise ValueError('Confirme o destinatário e o conteúdo antes de enviar.')
        row = store.db.execute('SELECT * FROM gf_mail WHERE id=?', (mid,)).fetchone()
        if not row or row['direction'] != 'out':
            raise ValueError('Rascunho não encontrado.')
        row = dict(row)
        if row['status'] == 'sent':
            return {'status': 'sent'}
        if row['status'] not in ('draft', 'failed'):
            raise ValueError('Esse envio precisa ser reconciliado ou já foi cancelado.')
        lead = store.lead(row['lead_id'])
        if lead['blocked'] or (lead['paused'] and row['mode'] == 'ai'):
            raise ValueError('O contato está bloqueado ou a SDR está pausada.')
        current_recipient = store.profile(lead['id'])['email'] or lead['contact']
        if email_address(current_recipient) != row['recipient']:
            raise ValueError('O e-mail do contato mudou. Cancele o rascunho antigo e prepare outro.')
        if not store.credentials.ready('smtp'):
            raise ValueError('Configure o SMTP antes de enviar.')
        try:
            email_address(store.credentials.get('GF_MAIL_FROM'))
        except ValueError:
            raise ValueError('O remetente configurado no SMTP é inválido. Corrija antes de enviar.') from None
        latest = store.db.execute("SELECT id FROM gf_mail WHERE lead_id=? AND direction='in' ORDER BY created DESC,rowid DESC LIMIT 1", (lead['id'],)).fetchone()
        if (latest['id'] if latest else '') != row['based_on']:
            raise ValueError('Chegou outra mensagem. Cancele este rascunho e gere uma resposta atualizada.')
        # Claim atômico antes de qualquer efeito (agenda, SMTP): só uma chamada passa daqui.
        with store.db:
            claimed = store.db.execute("UPDATE gf_mail SET status='sending',error='',updated=? WHERE id=? AND status IN ('draft','failed')", (stamp(), mid)).rowcount
            if claimed == 1:
                store.db.execute('INSERT INTO gf_attempts(mail_id,created) VALUES (?,?)',(mid,stamp()))
        if claimed != 1:
            raise ValueError('Esse envio já está em andamento ou foi concluído.')
        def release():
            with store.db:
                store.db.execute("UPDATE gf_mail SET status=?,updated=? WHERE id=? AND status='sending'", (row['status'], stamp(), mid))
        try:
            result = json.loads(row['plan'])
            if result.get('reserve'):
                store.reserve(lead['id'], result['reserve'], store.config(), source='real', attendee=row['recipient'])
                result['reserve'] = ''
                row['plan'] = json.dumps(result, ensure_ascii=False)
                with store.db:
                    store.db.execute('UPDATE gf_mail SET plan=? WHERE id=?', (row['plan'], mid))
            status, error = Mail(store.credentials).send(row)
        except Exception:
            release()  # nada foi aceito pelo SMTP: volta ao estado anterior
            raise
        if status == 'sent':
            try:
                self.sent(store, row)
            except Exception:
                with store.db:
                    store.db.execute("UPDATE gf_mail SET status='unknown',error=?,updated=? WHERE id=? AND applied=0", ('Enviado, mas não registrado. Concilie na caixa Enviados.', stamp(), mid))
                raise ValueError('O e-mail foi aceito pelo SMTP, mas não foi registrado. Confira a caixa Enviados e concilie.') from None
        else:
            with store.db:
                store.db.execute('UPDATE gf_mail SET status=?,error=?,updated=? WHERE id=?', (status, error, stamp(), mid))
        return {'status': status, 'error': error}

    def poll(self, store):
        transport = Mail(store.credentials)
        connection = transport.imap()
        added, ignored, account = 0, 0, transport.account()
        try:
            validity_raw = connection.response('UIDVALIDITY')[1]
            validity = (validity_raw[0] or b'').decode() if validity_raw else ''
            if not validity:
                raise ValueError('O servidor IMAP não informou UIDVALIDITY.')
            cursor = store.db.execute('SELECT * FROM gf_cursors WHERE account=?', (account,)).fetchone()
            status, result = connection.uid('search', None, 'ALL')
            if status != 'OK':
                raise ValueError('Não foi possível consultar a caixa de entrada.')
            all_ids = [int(value) for value in (result[0] or b'').split()]
            if not cursor or cursor['validity'] != validity:
                with store.db:
                    store.db.execute('INSERT OR REPLACE INTO gf_cursors VALUES (?,?,?)', (account, validity, max(all_ids, default=0)))
                return {'added': 0, 'ignored': 0, 'initialized': True, 'reset': bool(cursor)}
            last = cursor['uid']
            for uid in sorted(value for value in all_ids if value > last)[:50]:
                receipt = store.db.execute('SELECT 1 FROM gf_receipts WHERE account=? AND validity=? AND uid=?', (account, validity, uid)).fetchone()
                if not receipt:
                    status, size_data = connection.uid('fetch', str(uid), '(RFC822.SIZE)')
                    raw_size = next((part for part in size_data if isinstance(part, bytes)), b'')
                    match = re.search(rb'RFC822.SIZE (\d+)', raw_size)
                    if status != 'OK' or not match:
                        raise ValueError('Falha ao consultar uma mensagem IMAP. A leitura será retomada na próxima atualização.')
                    if int(match[1]) <= 2_000_000:
                        status, chunks = connection.uid('fetch', str(uid), '(BODY.PEEK[])')
                        raw = next((part[1] for part in chunks if isinstance(part, tuple)), None)
                        if status != 'OK' or raw is None:
                            raise ValueError('Falha ao ler uma mensagem IMAP. Tente novamente.')
                        message = email.message_from_bytes(raw, policy=default)
                        if self.receive(store, message, account, validity, uid):
                            added += 1
                        else:
                            ignored += 1
                    else:
                        ignored += 1
                with store.db:
                    store.db.execute('INSERT OR IGNORE INTO gf_receipts VALUES (?,?,?)', (account, validity, uid))
                    store.db.execute('INSERT OR REPLACE INTO gf_cursors VALUES (?,?,?)', (account, validity, uid))
            return {'added': added, 'ignored': ignored, 'initialized': False, 'remaining': max(0,len([value for value in all_ids if value>last])-50)}
        finally:
            try:
                connection.logout()
            except Exception:  # noqa: S110
                pass

    def receive(self, store, message, account, validity, uid):
        if message.get('Auto-Submitted', 'no').lower() != 'no':
            return False
        sender_name, address = email.utils.parseaddr(str(message.get('From', '')))
        try:
            address = email_address(address)
        except ValueError:
            return False
        if address == store.credentials.get('GF_MAIL_FROM').lower():
            return False
        external = str(message.get('Message-ID', '')).strip()
        external = external if re.fullmatch(r'<[^<>\s]{1,450}>', external) else '<' + account + '.' + validity + '.' + str(uid) + '@imap.invalid>'
        if store.db.execute('SELECT id FROM gf_mail WHERE external_id=?', (external,)).fetchone():
            return False
        lid = store.duplicate({'email': address})
        if not lid and store.credentials.get('GF_MAIL_NEW_SENDERS', '0') != '1':
            return False
        try:
            body = mail_body(message)
        except (LookupError, UnicodeError, ValueError):
            return False
        if not body:
            return False
        mid = uuid.uuid4().hex
        with store.db:
            if not lid:
                row = store.validate_profile({'name': sender_name or address, 'contact': address, 'origin': 'Inbound', 'source': 'E-mail recebido'})
                lid = store.insert_profile(row)
            store.db.execute('''INSERT INTO gf_mail(id,lead_id,direction,recipient,subject,body,mode,status,external_id,created,updated)
              VALUES (?,?,?,?,?,?,?,?,?,?,?)''', (mid, lid, 'in', address, re.sub(r'[\r\n]+',' ',str(message.get('Subject', 'Sem assunto')))[:200], body, 'received', 'received', external, stamp(), stamp()))
            store.db.execute('INSERT INTO messages(lead_id,role,text,created,provider) VALUES (?,?,?,?,?)', (lid, 'user', body, stamp(), 'E-mail recebido · IMAP'))
            acquisition = store.profile(lid)['source'] or store.lead(lid)['origin']
            store.db.execute('INSERT INTO gf_events(lead_id,kind,mode,acquisition,created) VALUES (?,?,?,?,?)', (lid, 'received', 'real', acquisition, stamp()))
            intent = ai.priority(body, owner_names(store.config()))
            store.db.execute('UPDATE leads SET updated=? WHERE id=?', (stamp(), lid))
            if intent == 'stop':
                store.db.execute("UPDATE leads SET blocked=1,paused=1,phase='stopped',followup='' WHERE id=?", (lid,))
                store.db.execute("UPDATE cadence_runs SET status='cancelled' WHERE lead_id=? AND status='active'", (lid,))
                store.db.execute("UPDATE gf_mail SET status='cancelled',error='Contato bloqueado',updated=? WHERE lead_id=? AND status IN ('draft','failed')", (stamp(), lid))
            elif intent == 'human':
                store.db.execute('UPDATE leads SET paused=1 WHERE id=?', (lid,))
        # Reading mail never sends a response. Draft creation and dispatch are explicit.
        return True

    def automatic_tick(self, store):
        """Reply only after the operator enabled the mode; never cold-send a lead list."""
        mode = store.credentials.automation
        if not mode['enabled']:
            return
        mode.update(last_run=stamp(),last_error='')
        result = self.poll(store)
        if result.get('initialized') or result.get('remaining'):
            return
        messages = store.db.execute("""SELECT m.* FROM gf_mail m JOIN leads l ON l.id=m.lead_id
          WHERE m.direction='in' AND l.paused=0 AND l.blocked=0
          AND m.id=(SELECT newest.id FROM gf_mail newest WHERE newest.lead_id=m.lead_id AND newest.direction='in' ORDER BY newest.created DESC,newest.rowid DESC LIMIT 1)
          AND NOT EXISTS (SELECT 1 FROM gf_mail sent WHERE sent.based_on=m.id AND sent.direction='out' AND sent.status='sent')
          AND NOT EXISTS (SELECT 1 FROM gf_mail pending WHERE pending.lead_id=m.lead_id AND pending.direction='out' AND pending.status IN ('draft','failed','unknown','sending'))
          ORDER BY m.created,m.rowid LIMIT 10""").fetchall()
        for message in messages:
            if not mode['enabled']:
                break
            attempted = store.db.execute('SELECT count(*) FROM gf_attempts WHERE substr(created,1,10)=?',(stamp()[:10],)).fetchone()[0]
            if attempted >= mode['limit']:
                mode['last_error'] = 'Limite diário de tentativas de envio atingido. O atendimento automático retoma no próximo dia.'
                break
            try:
                pending = self.draft(store,{'id':message['lead_id'],'mode':'ai'})
                outcome = self.dispatch(store,pending['id'],True)
                if outcome['status'] != 'sent':
                    mode['last_error'] = outcome.get('error') or 'Confira o envio pendente antes de continuar.'
            except ValueError as exc:
                mode['last_error'] = str(exc)
        if mode['enabled'] and mode['calendar'] and not store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='google_vault'").fetchone():
            synced = store.sync_calendar()
            if synced['errors']:
                mode['last_error'] = ' '.join(synced['errors'])[:1000]

    def worker(self, path, stop):
        while not stop.wait(60):
            if not RUNTIME.automation['enabled'] or not self.lock.acquire(blocking=False):
                continue
            store = None
            try:
                store = GrowthStore(path())
                self.automatic_tick(store)
            except Exception:
                RUNTIME.automation['last_error'] = 'A atualização automática não foi concluída. Confira as conexões e os envios pendentes.'
            finally:
                if store:
                    store.db.close()
                self.lock.release()
