"""Fase 1B: API de agentes, propostas pendentes, aprovação humana, temperatura canônica e auditoria."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import main, agents, database
from backend.commercial import NOTES_MAX
from backend.team import AccessError, TeamStore, authorize
from backend.temperature import temperature

class AgentAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.path = self.base / 'sdr.sqlite3'
        self.patches = [patch.object(main, 'BASE', self.base), patch.object(main, 'DB', self.path)]
        for p in self.patches:
            p.start()
        self.client = TestClient(main.app, base_url='http://127.0.0.1:8780')
        self.client.__enter__()
        self.headers = {'X-SDR-Token': self.client.get('/api/session').json()['token']}
        self.client.post('/api/auth/setup', json={'password': 'Test.Manager.2030'}, headers=self.headers)
        self.anon = TestClient(main.app, base_url='http://127.0.0.1:8780')  # sem cookie de sessão
        self.lid = self.client.post('/api/action', json={'action': 'create', 'name': 'Ana', 'company': 'Loja Ana'},
                                    headers=self.headers).json()['id']
        self.comercial = self.token('comercial', ('leads:read',))
        self.classificador = self.token('classificador', agents.SCOPES)

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for p in self.patches:
            p.stop()
        self.temp.cleanup()

    # helpers
    def token(self, name, scopes):
        store = TeamStore(self.path)
        try:
            return agents.create_key(store.db, name, scopes)
        finally:
            store.db.close()

    def fact(self, field, value, lid=None):
        store = TeamStore(self.path)
        try:
            return store.record_info(lid or self.lid, field, value)
        finally:
            store.db.close()

    def ag(self, method, path, token=None, **kw):
        headers = {'Authorization': 'Bearer %s' % token} if token else {}
        return getattr(self.client, method)('/api/agent/v1' + path, headers=headers, **kw)

    def decide(self, pid, approve, motivo=''):
        action = 'gf_proposal_approve' if approve else 'gf_proposal_reject'
        return self.client.post('/api/action', json={'action': action, 'proposal': pid, 'motivo': motivo},
                                headers=self.headers)

    def db(self):
        return sqlite3.connect(self.path)

    def test_create_leads_only_new_with_contact_and_source(self):
        luiza = self.token('luiza', (agents.CREATE_SCOPE,))
        good = {'company': 'Padaria X', 'contact': '(81) 3333-4444', 'source': 'site oficial'}
        body = {'leads': [good, good, {'company': 'Sem Contato', 'source': 's'}, {'company': 'Sem Fonte', 'email': 'a@x.com.br'}]}
        for token in (self.comercial, self.classificador):
            self.assertEqual(self.ag('post', '/leads', token, json=body).status_code, 403)
        self.assertEqual(self.ag('post', '/leads', json=body).status_code, 401)
        r = self.ag('post', '/leads', luiza, json=body)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual((r.json()['created'], [i['item'] for i in r.json()['skipped']]), (1, [2, 3, 4]))
        with self.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM leads').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM team_assignments WHERE lead_id=?', (r.json()['ids'][0],)).fetchone()[0], 1)
        self.assertEqual(self.ag('get', '/leads', luiza).status_code, 403)
        self.assertEqual(self.ag('post', '/leads', luiza, json={'leads': [good] * 51}).status_code, 422)
        with patch.object(agents, 'MAX_DIA', 1):
            r = self.ag('post', '/leads', luiza, json={'leads': [{**good, 'company': 'Y', 'contact': '(81) 3333-5555'}]})
        self.assertEqual(r.json()['created'], 0)

    def test_create_leads_reports_unknown_fields_and_keeps_notes(self):
        luiza = self.token('luiza', (agents.CREATE_SCOPE,))
        base = {'company': 'Padaria N', 'contact': '(81) 3333-6666', 'source': 'mapa'}
        body = {'leads': [{**base, 'notes': 'Linha 1\nLinha 2'},
                          {**base, 'company': 'Outra', 'contact': '(81) 3333-7777', 'foo': 'x'},
                          {**base, 'company': 'Longa', 'contact': '(81) 3333-8888', 'notes': 'x' * (NOTES_MAX + 1)}]}
        r = self.ag('post', '/leads', luiza, json=body)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()['created'], 1)
        motivos = {i['item']: i['motivo'] for i in r.json()['skipped']}
        self.assertIn('foo', motivos[2])
        self.assertIn('notes', motivos[3])
        with self.db() as db:
            self.assertEqual(db.execute('SELECT notes FROM leads WHERE id=?', (r.json()['ids'][0],)).fetchone()[0], 'Linha 1\nLinha 2')

    def test_create_leads_rejects_non_text_fields(self):
        luiza = self.token('luiza', (agents.CREATE_SCOPE,))
        body = {'leads': [{'name': {'x': 1}, 'contact': ['(81) 3333-4444'], 'source': 'mapa'},
                          {'company': 'Tags', 'contact': '(81) 3333-9999', 'source': 'mapa', 'tags': 5}]}
        r = self.ag('post', '/leads', luiza, json=body)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()['created'], 0)
        self.assertIn('texto', r.json()['skipped'][0]['motivo'])
        self.assertIn('tags', r.json()['skipped'][1]['motivo'])

    def test_agent_flood_does_not_throttle_panel(self):
        for _ in range(305):
            self.ag('get', '/leads', 'lixo')
        self.assertEqual(self.client.get('/api/state', headers=self.headers).status_code, 200)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM gf_agent_audit WHERE agent='desconhecido'").fetchone()[0], 0)
        self.assertEqual(self.ag('get', '/leads', 'lixo').status_code, 429)

    def test_invalid_token_is_rejected_before_reading_the_body(self):
        r = self.client.post('/api/agent/v1/leads', content=b'{nao json',
                             headers={'Authorization': 'Bearer lixo', 'Content-Type': 'application/json'})
        self.assertEqual(r.status_code, 401)

    def test_agent_routes_reject_huge_ids(self):
        big = 10 ** 21
        self.assertIn(self.ag('get', '/leads?after=%d' % big, self.classificador).status_code, (404, 422))
        self.assertIn(self.ag('get', '/leads/%d' % big, self.classificador).status_code, (404, 422))
        r = self.ag('post', '/proposals', self.classificador, json={'lead_id': big, 'tipo': 'temperatura', 'valor': 'quente',
                                                                     'justificativa': 'x' * 20, 'evidencias': []})
        self.assertIn(r.status_code, (404, 422))

    def test_agent_route_database_lock_is_503(self):
        with patch.object(agents, 'leads_page', side_effect=database.sqlite3.OperationalError('database is locked')):
            r = self.ag('get', '/leads', self.classificador)
        self.assertEqual(r.status_code, 503)

    def test_csv_standard_requires_phone_email_and_no_site(self):
        import ferramentas
        ok = {'contato': '(81) 3333-4444', 'email': 'a@x.com.br', 'site': 'sem site'}
        self.assertEqual(ferramentas.lead_padrao(ok), [])
        for bad in ({'contato': ''}, {'contato': 'a@x.com.br'}, {'email': ''}, {'site': 'https://x.com.br'}, {'site': ''}):
            self.assertEqual(len(ferramentas.lead_padrao({**ok, **bad})), 1, bad)

    def test_csv_standard_accepts_weak_or_offline_site(self):
        import ferramentas
        row = {'contato': '(81) 98888-7777', 'email': '', 'site': ''}
        for site in ('sem site', 'Site não localizado', 'fora do ar', 'site fraco'):
            self.assertEqual(ferramentas.lead_padrao({**row, 'site': site}, email=False), [], site)
        for site in ('https://x.com.br', 'site bom', ''):
            self.assertEqual(len(ferramentas.lead_padrao({**row, 'site': site}, email=False)), 1, site)

    def test_import_script_explains_csv_without_separator(self):
        import argparse
        import ferramentas
        (self.base / 'uma.csv').write_text('Nome\nAna\nBia\n', encoding='utf-8')
        (self.base / 'token').write_text('x', encoding='utf-8')
        args = argparse.Namespace(csv=self.base / 'uma.csv', token_arquivo=self.base / 'token')
        with patch.dict('os.environ', {'GF_CRM_URL': 'http://127.0.0.1:9'}), self.assertRaises(SystemExit) as ctx:
            ferramentas.importar_leads(args)
        self.assertIn('separador', str(ctx.exception.code))

    def test_csv_standard_without_email_only_when_asked(self):
        import ferramentas
        row = {'contato': '(81) 98888-7777', 'email': '', 'site': 'sem site'}
        self.assertEqual(ferramentas.lead_padrao(row), ['sem e-mail'])
        self.assertEqual(ferramentas.lead_padrao(row, email=False), [])
        self.assertEqual(len(ferramentas.lead_padrao({**row, 'site': ''}, email=False)), 1)
        self.assertEqual(len(ferramentas.lead_padrao({**row, 'contato': ''}, email=False)), 1)

    def propose(self, valor, evidencias=None, token=None, lid=None):
        body = {'lead_id': lid or self.lid, 'tipo': 'temperatura', 'valor': valor,
                'justificativa': 'Fatos informados sustentam a temperatura.',
                'evidencias': evidencias or [{'campo': 'interest', 'trecho': 'quer gerar novos contatos'}]}
        return self.ag('post', '/proposals', token or self.classificador, json=body)

    def seed_facts(self):
        self.fact('interest', 'quer gerar novos contatos')
        self.fact('company', 'Loja Ana')
        self.fact('activity', 'moda')  # 3 fatos -> morno

    # 1. agente consulta lead autorizado
    def test_agent_reads_authorized_lead_without_contact_data(self):
        self.seed_facts()
        r = self.ag('get', '/leads', self.comercial)
        self.assertEqual(r.status_code, 200)
        text = r.text
        self.assertIn('Loja Ana', text)
        self.assertNotIn('contact', text)
        self.assertNotIn('ana@', text)
        one = self.ag('get', '/leads/%d' % self.lid, self.comercial).json()
        self.assertNotIn('fatos', one)  # comercial não tem facts:read
        self.assertEqual(one['temperatura_base'], {'valor': 'morno', 'fatos_contados': 3})

    # 2. agente tenta recurso não autorizado
    def test_unauthorized_resources_are_refused(self):
        self.seed_facts()
        self.assertEqual(self.ag('get', '/leads/%d' % self.lid).status_code, 401)  # sem token
        self.assertEqual(self.ag('get', '/leads', 'token-falso').status_code, 401)
        self.assertEqual(self.propose('morno', token=self.comercial).status_code, 403)  # sem escopo de proposta
        self.assertEqual(self.ag('get', '/proposals', self.comercial).status_code, 200)
        # token de agente não abre rotas de sessão, mesmo sem cookie
        bearer = {'Authorization': 'Bearer %s' % self.classificador}
        self.assertIn(self.anon.get('/api/state', headers=bearer).status_code, (401, 403))
        self.assertIn(self.anon.post('/api/action', json={'action': 'gf_proposal_approve', 'proposal': 1}, headers=bearer).status_code, (401, 403))

    def test_revoked_token_stops_working(self):
        store = TeamStore(self.path)
        agents.revoke_key(store.db, 'classificador')
        store.db.close()
        self.assertEqual(self.ag('get', '/leads', self.classificador).status_code, 401)

    # 3. proposta válida
    def test_valid_proposal_is_created_pending_and_audited(self):
        self.seed_facts()
        r = self.propose('quente')  # base morno, sobe um nível, com evidência real
        self.assertEqual(r.status_code, 201, r.text)
        pid = r.json()['id']
        with self.db() as db:
            row = db.execute('SELECT status,valor_base,valor_proposto,fatos_contados,agent FROM gf_proposals WHERE id=?', (pid,)).fetchone()
            audit = db.execute("SELECT result FROM gf_agent_audit WHERE agent='classificador' AND action='proposta'").fetchall()
        self.assertEqual(row, ('pendente', 'morno', 'quente', 3, 'classificador'))
        self.assertEqual(audit, [('ok',)])

    # 4. agente tenta alterar lead diretamente
    def test_agent_cannot_change_leads(self):
        before = self.client.get('/api/state', headers=self.headers).json()['leads'][0]
        for method in ('put', 'patch', 'delete'):
            self.assertIn(self.ag(method, '/leads/%d' % self.lid, self.classificador).status_code, (404, 405))
        r = self.anon.post('/api/action', json={'action': 'team_move', 'id': self.lid, 'stage': 'won'},
                           headers={'Authorization': 'Bearer %s' % self.classificador})
        self.assertIn(r.status_code, (401, 403))
        after = self.client.get('/api/state', headers=self.headers).json()['leads'][0]
        self.assertEqual(before['phase'], after['phase'])

    # 5. agente tenta aprovar a própria proposta
    def test_agent_cannot_approve_its_own_proposal(self):
        self.seed_facts()
        pid = self.propose('quente').json()['id']
        r = self.anon.post('/api/action', json={'action': 'gf_proposal_approve', 'proposal': pid},
                           headers={'Authorization': 'Bearer %s' % self.classificador})
        self.assertIn(r.status_code, (401, 403))
        with self.db() as db:
            self.assertEqual(db.execute('SELECT status FROM gf_proposals WHERE id=?', (pid,)).fetchone()[0], 'pendente')
            self.assertIsNone(db.execute('SELECT 1 FROM gf_lead_temperature WHERE lead_id=?', (self.lid,)).fetchone())

    def test_seller_cannot_decide_proposals(self):
        store = TeamStore(self.path)
        try:
            seller = {'id': 9, 'role': 'seller', 'permissions': ['create', 'edit', 'move']}
            with self.assertRaises(AccessError):
                authorize(store, seller, {'action': 'gf_proposal_approve', 'proposal': 1})
        finally:
            store.db.close()

    # 6. proposta duplicada
    def test_duplicate_pending_proposal_is_refused(self):
        self.seed_facts()
        self.assertEqual(self.propose('quente').status_code, 201)
        self.assertEqual(self.propose('morno').status_code, 409)

    # 7. aprovação válida
    def test_valid_approval_sets_official_temperature_and_audits(self):
        self.seed_facts()
        pid = self.propose('quente').json()['id']
        r = self.decide(pid, True)
        self.assertEqual(r.status_code, 200, r.text)
        state = self.client.get('/api/state', headers=self.headers).json()
        self.assertEqual(state['lead_temperature'][str(self.lid)], 'quente')
        one = self.ag('get', '/leads/%d' % self.lid, self.classificador).json()
        self.assertEqual((one['temperatura'], one['temperatura_oficial']), ('quente', 'quente'))
        with self.db() as db:
            self.assertEqual(db.execute("SELECT status,valor_anterior FROM gf_proposals WHERE id=?", (pid,)).fetchone(), ('aprovada', 'morno'))
            detail = db.execute("SELECT detail FROM team_audit WHERE action='agent_proposal_approve'").fetchone()[0]
        self.assertIn('"proposal_id": %d' % pid, detail)

    # 8. rejeição preserva a proposta com motivo
    def test_rejection_keeps_proposal_with_reason(self):
        self.seed_facts()
        pid = self.propose('quente').json()['id']
        self.assertEqual(self.decide(pid, False, 'Gerente discorda do prazo.').status_code, 200)
        with self.db() as db:
            row = db.execute('SELECT status,motivo FROM gf_proposals WHERE id=?', (pid,)).fetchone()
            self.assertEqual(row, ('rejeitada', 'Gerente discorda do prazo.'))
            self.assertIsNotNone(db.execute("SELECT 1 FROM team_audit WHERE action='agent_proposal_reject'").fetchone())
        self.assertEqual(self.decide(pid, True).status_code, 400)  # já decidida

    def test_decide_is_atomic_against_concurrent_decision(self):
        # Outra conexão rejeita entre a leitura e a gravação: a aprovação não pode sobrescrever.
        self.seed_facts()
        pid = self.propose('quente').json()['id']
        original = agents.base
        def base(db, lid):
            with self.db() as other:
                other.execute("UPDATE gf_proposals SET status='rejeitada' WHERE id=?", (pid,))
                other.commit()
            return original(db, lid)
        with patch.object(agents, 'base', base):
            self.assertEqual(self.decide(pid, True).status_code, 400)
        with self.db() as db:
            self.assertEqual(db.execute('SELECT status FROM gf_proposals WHERE id=?', (pid,)).fetchone()[0], 'rejeitada')

    # proposta obsoleta: fatos mudaram antes da aprovação
    def test_proposal_becomes_obsolete_when_facts_change(self):
        self.seed_facts()
        pid = self.propose('quente').json()['id']
        for field, value in [('process', 'indicação'), ('difficulty', 'sem retorno'), ('timing', 'agora')]:
            self.fact(field, value)  # agora 6 fatos -> base quente, não mais morno
        r = self.decide(pid, True)
        self.assertEqual(r.status_code, 400)
        self.assertIn('obsoleta', r.json()['error'])
        with self.db() as db:
            self.assertEqual(db.execute('SELECT status FROM gf_proposals WHERE id=?', (pid,)).fetchone()[0], 'obsoleta')
            self.assertIsNone(db.execute('SELECT 1 FROM gf_lead_temperature WHERE lead_id=?', (self.lid,)).fetchone())

    # evidências e limites
    def test_proposal_limits_and_evidence(self):
        self.fact('company', 'Loja Ana')  # base frio, 1 fato
        self.assertEqual(self.propose('quente').status_code, 422)  # dois níveis acima
        self.assertEqual(self.propose('morno', [{'campo': 'interest', 'trecho': 'inventado'}]).status_code, 422)
        self.assertEqual(self.propose('morno', [{'campo': 'next_action', 'trecho': 'x'}]).status_code, 422)
        self.assertEqual(self.propose('morno', [{'campo': 'company', 'trecho': 'Loja Ana'}]).status_code, 201)

    def test_blocked_lead_gets_no_proposal(self):
        self.seed_facts()
        with self.db() as db, db:
            db.execute('UPDATE leads SET blocked=1 WHERE id=?', (self.lid,))
        self.assertEqual(self.propose('morno').status_code, 403)

    # 9. auditoria das duas trilhas
    def test_agent_audit_records_reads_and_denials(self):
        self.ag('get', '/leads', self.comercial)
        self.propose('morno', token=self.comercial)
        with self.db() as db:
            rows = db.execute('SELECT agent,action,result FROM gf_agent_audit ORDER BY id').fetchall()
        self.assertIn(('comercial', 'leitura', 'ok'), rows)
        self.assertIn(('comercial', 'proposta', 'negado 403'), rows)

    # 10. limites de classificação; 11. next_action fora da contagem
    def test_temperature_boundaries(self):
        self.assertEqual([temperature(n) for n in (0, 2, 3, 5, 6, 7)], ['frio', 'frio', 'morno', 'morno', 'quente', 'quente'])

    def test_next_action_is_not_a_fact(self):
        self.fact('interest', 'x')
        self.fact('company', 'y')
        self.fact('next_action', 'mandar proposta')
        self.fact('timing', 'mês que vem')
        self.fact('activity', 'z')
        with self.db() as db:
            count = agents.fact_count(db, self.lid)
        self.assertEqual(count, 4)  # 4 fatos reais; next_action não conta
        self.assertEqual(temperature(count), 'morno')

    # 12. consistência entre consumidores
    def test_all_readers_agree_on_temperature(self):
        for field, value in [('interest', 'a'), ('company', 'b'), ('activity', 'c'), ('timing', 'd'),
                             ('process', 'e'), ('next_action', 'f')]:
            known = self.fact(field, value)[1]
        self.assertEqual(known, 5)  # next_action não conta: 5 fatos -> morno
        store = TeamStore(self.path)
        try:
            from_crm = store.lead_temperatures({self.lid})[self.lid]
        finally:
            store.db.close()
        from_agent = self.ag('get', '/leads/%d' % self.lid, self.classificador).json()['temperatura_base']['valor']
        self.assertEqual((from_crm, from_agent), ('morno', 'morno'))

    def test_manager_state_lists_proposals_with_evidence(self):
        self.seed_facts()
        self.propose('quente')
        state = self.client.get('/api/state', headers=self.headers).json()
        self.assertEqual(state['proposals'][0]['status'], 'pendente')
        self.assertEqual(state['proposals'][0]['evidencias'][0]['campo'], 'interest')
        self.assertEqual(state['proposals'][0]['company'], 'Loja Ana')


if __name__ == '__main__':
    unittest.main()

