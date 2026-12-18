"""Captura pública do formulário do site do cliente (degrau 2B, tarefa 17)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import captura, main, security
from backend.database import connect

SITE = 'https://clinica-exemplo.com.br'
OK = {'nome': 'Maria Souza', 'telefone': '(81) 99999-1234', 'email': 'maria@example.test',
      'mensagem': 'Quero saber o preço da limpeza de pele.', 'origem': 'Página de serviços',
      'consentimento': True, 'site': ''}


class CapturaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.patches = [patch.object(main, 'BASE', base), patch.object(main, 'DB', base / 'sdr.sqlite3'),
                        patch.object(security, 'limiter', security.RateLimiter()),
                        patch.dict('os.environ', {'GF_CAPTURA_ORIGENS': SITE})]
        for p in self.patches:
            p.start()
        self.client = TestClient(main.app, base_url='http://127.0.0.1:8780')
        self.client.__enter__()
        self.headers = headers = {'X-SDR-Token': self.client.get('/api/session').json()['token']}
        self.assertEqual(self.client.post('/api/auth/setup', json={'password': 'Manager.Password.2030'}, headers=headers).status_code, 200)

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def send(self, body=None, origin=SITE, **kwargs):
        headers = {'Origin': origin} if origin else {}
        return self.client.post('/captura', json=OK if body is None else body, headers=headers, **kwargs)

    def leads(self):
        with connect(main.DB) as db:
            return db.execute('SELECT l.id,l.name,l.contact,l.origin,l.notes,p.source,m.tags FROM leads l '
                              'JOIN gf_profiles p ON p.lead_id=l.id JOIN lead_meta m ON m.lead_id=l.id').fetchall()

    def audit(self):
        with connect(main.DB) as db:
            return db.execute("SELECT action,result,detail FROM gf_agent_audit WHERE agent='site'").fetchall()

    def test_desligada_sem_origens_configuradas(self):
        with patch.dict('os.environ', {'GF_CAPTURA_ORIGENS': ''}):
            self.assertEqual(self.send().status_code, 404)
        self.assertEqual(self.leads(), [])

    def test_contato_valido_entra_no_crm_como_inbound_do_site(self):
        response = self.send()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['access-control-allow-origin'], SITE)
        self.assertNotIn('access-control-allow-credentials', response.headers)
        [(lid, name, contact, origin, notes, source, tags)] = self.leads()
        self.assertEqual((name, origin, source, tags), ('Maria Souza', 'Inbound', 'Site (formulário)', 'site'))
        self.assertIn('limpeza de pele', notes)
        self.assertIn('Consentimento', notes)
        with connect(main.DB) as db:
            manager = db.execute("SELECT id FROM team_users WHERE role='manager'").fetchone()[0]
            self.assertEqual(db.execute('SELECT user_id FROM team_assignments WHERE lead_id=?', (lid,)).fetchone()[0], manager)
        [(action, result, detail)] = self.audit()
        self.assertEqual((action, result), ('captura', 'ok'))
        self.assertNotIn('Maria', detail)  # auditoria sem dado pessoal

    def test_origem_de_outro_site_ou_sem_origem_e_recusada(self):
        self.assertEqual(self.send(origin='https://outro-site.com.br').status_code, 403)
        self.assertEqual(self.send(origin=None).status_code, 403)
        self.assertEqual(self.send(origin='http://clinica-exemplo.com.br').status_code, 403)
        self.assertEqual(self.leads(), [])

    def test_preflight_libera_so_o_site_do_cliente(self):
        ok = self.client.options('/captura', headers={'Origin': SITE, 'Access-Control-Request-Method': 'POST',
                                                      'Access-Control-Request-Headers': 'content-type'})
        self.assertEqual(ok.status_code, 204)
        self.assertEqual(ok.headers['access-control-allow-origin'], SITE)
        self.assertEqual(ok.headers['access-control-allow-methods'], 'POST')
        bad = self.client.options('/captura', headers={'Origin': 'https://outro-site.com.br'})
        self.assertEqual(bad.status_code, 403)
        self.assertNotIn('access-control-allow-origin', bad.headers)

    def test_sem_consentimento_nao_salva(self):
        for value in (False, 'sim', None):
            self.assertEqual(self.send({**OK, 'consentimento': value}).status_code, 422)
        self.assertEqual(self.leads(), [])

    def test_campos_obrigatorios_e_desconhecidos(self):
        limit = patch.object(captura, 'LIMITE_IP', 50)  # aqui só a validação; tentativas inválidas também contam no limite
        limit.start()
        self.addCleanup(limit.stop)
        self.assertEqual(self.send({**OK, 'telefone': ''}).status_code, 422)
        self.assertEqual(self.send({**OK, 'telefone': '123'}).status_code, 422)
        self.assertEqual(self.send({**OK, 'nome': ''}).status_code, 422)
        self.assertEqual(self.send({**OK, 'mensagem': 'x' * 1001}).status_code, 422)
        self.assertEqual(self.send({**OK, 'empresa': 'A', 'tags': 'vip'}).status_code, 422)
        self.assertEqual(self.send({**OK, 'nome': ['lista']}).status_code, 422)
        self.assertEqual(self.leads(), [])

    def test_robo_que_preenche_campo_escondido_recebe_ok_sem_salvar(self):
        response = self.send({**OK, 'site': 'https://spam.example'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.leads(), [])
        self.assertEqual([a[:2] for a in self.audit()], [('captura', 'robo')])

    def test_contato_repetido_nao_duplica_nem_revela_que_existe(self):
        first, second = self.send(), self.send({**OK, 'nome': 'Outra Pessoa'})
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(first.json(), second.json())
        self.assertEqual(len(self.leads()), 1)
        self.assertEqual([a[1] for a in self.audit()], ['ok', 'duplicado'])

    def test_limite_de_envios_por_ip(self):
        for n in range(captura.LIMITE_IP):
            self.assertEqual(self.send({**OK, 'telefone': f'(81) 98888-{n:04d}', 'email': f'p{n}@example.test'}).status_code, 200)
        self.assertEqual(self.send({**OK, 'telefone': '(81) 97777-0000'}).status_code, 429)
        self.assertEqual(len(self.leads()), captura.LIMITE_IP)

    def test_so_json_pequeno(self):
        response = self.client.post('/captura', content='nome=x', headers={'Origin': SITE, 'Content-Type': 'application/x-www-form-urlencoded'})
        self.assertEqual(response.status_code, 415)
        big = json.dumps({**OK, 'mensagem': 'x' * 9000})
        response = self.client.post('/captura', content=big, headers={'Origin': SITE, 'Content-Type': 'application/json'})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.leads(), [])

    def test_painel_mostra_tempo_ate_a_primeira_resposta(self):
        self.send()
        self.send({**OK, 'telefone': '(81) 98888-0001', 'email': 'b@example.test'})
        [first, second] = sorted(r[0] for r in self.leads())
        from datetime import timedelta
        from backend.core import now
        with connect(main.DB) as db:  # chegaram há 90 min
            db.execute('UPDATE leads SET created=? WHERE id IN (?,?)',
                       ((now() - timedelta(minutes=90)).isoformat(timespec='seconds'), first, second))
            db.commit()
        moved = self.client.post('/api/action', json={'action': 'team_move', 'id': first, 'stage': 'contacted'}, headers=self.headers)
        self.assertEqual(moved.status_code, 200, moved.text)
        site = self.client.get('/api/state', headers=self.headers).json()['team']['site_response']
        self.assertEqual((site['total'], site['responded'], site['waiting'], site['waiting_over_1h']), (2, 1, 1, 1))
        self.assertTrue(85 <= site['median_minutes'] <= 95, site)

    def test_painel_sem_contatos_do_site(self):
        site = self.client.get('/api/state', headers=self.headers).json()['team']['site_response']
        self.assertEqual(site, {'total': 0, 'responded': 0, 'waiting': 0, 'waiting_over_1h': 0, 'median_minutes': None})

    def test_origens_configuradas_precisam_ser_https(self):
        with patch.dict('os.environ', {'GF_CAPTURA_ORIGENS': 'http://inseguro.com.br'}):
            self.assertEqual(self.send(origin='http://inseguro.com.br').status_code, 404)


if __name__ == '__main__':
    unittest.main()
