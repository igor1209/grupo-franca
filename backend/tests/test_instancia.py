"""Uma instância do CRM por cliente: porta, pasta de dados e chaves próprias (degrau 2B, tarefa 16)."""
import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def clean_env():
    # Sem GF_* do operador; logs de segurança e chave do banco nunca caem nos arquivos reais.
    env = {k: v for k, v in os.environ.items() if not k.startswith('GF_')}
    scratch = tempfile.mkdtemp(prefix='gf_inst_test_')
    env.update(GF_SECURITY_LOG=os.path.join(scratch, 'security.log'), GF_VOICE_EVENT_LOG=os.path.join(scratch, 'voice.log'))
    return env


def run_python(code, **env):
    full = clean_env()
    full.update(env)
    return subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=full, capture_output=True, text=True, timeout=60)


def nova_instancia(*args):
    return subprocess.run([sys.executable, 'ferramentas.py', 'nova-instancia', *args], cwd=ROOT, env=clean_env(),
                          capture_output=True, text=True, timeout=60)


class PortaTests(unittest.TestCase):
    PROBE = ('import json; from backend import security as s;'
             'print(json.dumps({"port": s.PORT, "origins": sorted(s.LOCAL_ORIGINS), "private": str(s.PRIVATE_DIR)}))')

    def test_porta_padrao_continua_8780(self):
        out = json.loads(run_python(self.PROBE).stdout)
        self.assertEqual(out['port'], 8780)
        self.assertIn('http://127.0.0.1:8780', out['origins'])

    def test_porta_da_instancia_muda_origem_aceita(self):
        out = json.loads(run_python(self.PROBE, GF_SDR_PORT='8801').stdout)
        self.assertEqual(out['port'], 8801)
        self.assertIn('http://127.0.0.1:8801', out['origins'])
        self.assertNotIn('http://127.0.0.1:8780', out['origins'])

    def test_porta_invalida_impede_o_inicio(self):
        for value in ('80', 'abc', '70000'):
            result = run_python(self.PROBE, GF_SDR_PORT=value)
            self.assertNotEqual(result.returncode, 0, value)
            self.assertIn('GF_SDR_PORT', result.stderr)

    def test_csp_libera_websocket_so_da_porta_da_instancia(self):
        code = ('from types import SimpleNamespace as N; from backend import security as s;'
                'r=N(headers={}); q=N(state=N(request_id="x"), url=N(scheme="http", hostname="127.0.0.1", path="/"));'
                's.apply_headers(q, r); print(r.headers["Content-Security-Policy"])')
        csp = run_python(code, GF_SDR_PORT='8801').stdout
        self.assertIn('ws://127.0.0.1:8801', csp)
        self.assertNotIn(':8780', csp)

    def test_chaves_ficam_na_pasta_privada_da_instancia(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = 'from backend import security as s, database as d; print(s.PRIVATE_DIR); print(d.key_file())'
            lines = run_python(code, GF_PRIVATE_DIR=tmp).stdout.split()
            self.assertEqual(lines, [tmp, str(Path(tmp) / 'db.key')])


class NovaInstanciaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_cria_pastas_chaves_e_ambiente_proprios(self):
        result = nova_instancia('clinica-a', '--porta', '8801', '--raiz', str(self.root))
        self.assertEqual(result.returncode, 0, result.stderr)
        base = self.root / 'clinica-a'
        for folder in ('dados', 'private'):
            self.assertEqual((base / folder).stat().st_mode & 0o777, 0o700)
        db_key = (base / 'private/db.key').read_text().strip()
        mfa_key = (base / 'private/mfa.key').read_text().strip()
        self.assertRegex(db_key, r'^[0-9a-f]{64}$')
        self.assertEqual(len(base64.b64decode(mfa_key, altchars=b'-_', validate=True)), 32)
        for name in ('db.key', 'mfa.key', '../painel.env'):
            self.assertEqual((base / 'private' / name).stat().st_mode & 0o777, 0o600)
        env = dict(line.split('=', 1) for line in (base / 'painel.env').read_text().split('\n') if '=' in line)
        self.assertEqual(env['GF_SDR_PORT'], '8801')
        self.assertEqual(env['GF_SDR_DATA_DIR'], str(base / 'dados'))
        self.assertEqual(env['GF_PRIVATE_DIR'], str(base / 'private'))
        self.assertNotIn(db_key, result.stdout + result.stderr)
        self.assertNotIn(mfa_key, result.stdout + result.stderr)

    def test_cada_cliente_tem_chaves_diferentes(self):
        nova_instancia('clinica-a', '--porta', '8801', '--raiz', str(self.root))
        nova_instancia('clinica-b', '--porta', '8802', '--raiz', str(self.root))
        for name in ('db.key', 'mfa.key'):
            self.assertNotEqual((self.root / 'clinica-a/private' / name).read_text(),
                                (self.root / 'clinica-b/private' / name).read_text())

    def test_recusa_nome_repetido_porta_repetida_e_portas_reservadas(self):
        self.assertEqual(nova_instancia('clinica-a', '--porta', '8801', '--raiz', str(self.root)).returncode, 0)
        before = (self.root / 'clinica-a/private/db.key').read_text()
        self.assertNotEqual(nova_instancia('clinica-a', '--porta', '8805', '--raiz', str(self.root)).returncode, 0)
        self.assertEqual((self.root / 'clinica-a/private/db.key').read_text(), before)
        self.assertNotEqual(nova_instancia('clinica-b', '--porta', '8801', '--raiz', str(self.root)).returncode, 0)
        for port in ('8780', '8781', '8791', '5173', '80'):
            self.assertNotEqual(nova_instancia('clinica-c', '--porta', port, '--raiz', str(self.root)).returncode, 0, port)
        self.assertFalse((self.root / 'clinica-b').exists())
        self.assertFalse((self.root / 'clinica-c').exists())

    def test_recusa_nome_que_escapa_da_pasta(self):
        for slug in ('../fora', 'Clinica A', '', 'a/b', '-x'):
            self.assertNotEqual(nova_instancia(slug, '--porta', '8801', '--raiz', str(self.root)).returncode, 0, slug)
        self.assertEqual([p for p in self.root.iterdir()], [])
        self.assertFalse((self.root.parent / 'fora').exists())


if __name__ == '__main__':
    unittest.main()
