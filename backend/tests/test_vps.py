"""CRM do cliente no servidor (degrau 2B, tarefa 18): endereço HTTPS, IP real atrás do proxy e backup por instância."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GF_')}
    scratch = tempfile.mkdtemp(prefix='gf_vps_test_')
    env.update(GF_SECURITY_LOG=os.path.join(scratch, 'security.log'), GF_VOICE_EVENT_LOG=os.path.join(scratch, 'voice.log'))
    env.update(extra)
    return env


def nova_instancia(root, *args):
    return subprocess.run([sys.executable, 'ferramentas.py', 'nova-instancia', *args, '--raiz', str(root)],
                          cwd=ROOT, env=clean_env(), capture_output=True, text=True, timeout=60)


def read_env(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line)


class EnderecoPublicoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_dominio_e_site_entram_no_ambiente_e_no_caddy(self):
        result = nova_instancia(self.root, 'clinica-a', '--porta', '8801',
                                '--dominio', 'crm-clinica-a.exemplo.com.br', '--site', 'https://clinica-a.com.br')
        self.assertEqual(result.returncode, 0, result.stderr)
        env = read_env(self.root / 'clinica-a/painel.env')
        self.assertEqual(env['GF_PUBLIC_ORIGIN'], 'https://crm-clinica-a.exemplo.com.br')
        self.assertEqual(env['GF_CAPTURA_ORIGENS'], 'https://clinica-a.com.br')
        caddy = (self.root / 'clinica-a/Caddyfile').read_text()
        self.assertIn('crm-clinica-a.exemplo.com.br {', caddy)
        self.assertIn('reverse_proxy 127.0.0.1:8801', caddy)

    def test_sem_dominio_nao_publica_nada(self):
        self.assertEqual(nova_instancia(self.root, 'clinica-a', '--porta', '8801').returncode, 0)
        env = read_env(self.root / 'clinica-a/painel.env')
        self.assertNotIn('GF_PUBLIC_ORIGIN', env)
        self.assertNotIn('GF_CAPTURA_ORIGENS', env)
        self.assertFalse((self.root / 'clinica-a/Caddyfile').exists())

    def test_recusa_dominio_ou_site_invalido_sem_criar_nada(self):
        for args in (('--dominio', 'http://crm.exemplo.com.br'), ('--dominio', 'localhost'), ('--dominio', 'crm.exemplo.com.br/painel'),
                     ('--site', 'http://clinica-a.com.br'), ('--site', 'clinica-a.com.br')):
            self.assertNotEqual(nova_instancia(self.root, 'clinica-a', '--porta', '8801', *args).returncode, 0, args)
        self.assertFalse((self.root / 'clinica-a').exists())


class IpRealTests(unittest.TestCase):
    def test_servidor_confia_no_ip_do_proxy_local_e_em_mais_nenhum(self):
        # O limite de envios da captura usa o IP do visitante; atrás do Caddy ele vem do X-Forwarded-For.
        code = 'import iniciar; print(iniciar.SERVIDOR["proxy_headers"], iniciar.SERVIDOR["forwarded_allow_ips"])'
        out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=clean_env(FORWARDED_ALLOW_IPS='*'),
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.split(), ['True', '127.0.0.1'], out.stderr)


@unittest.skipUnless(shutil.which('gpg') and shutil.which('sqlite3'), 'gpg e sqlite3 são necessários para o backup')
class BackupPorInstanciaTests(unittest.TestCase):
    def test_backup_usa_chaves_e_pasta_da_propria_instancia(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(nova_instancia(root, 'clinica-a', '--porta', '8801').returncode, 0)
            base = root / 'clinica-a'
            env = clean_env(**read_env(base / 'painel.env'), GF_PYTHON=sys.executable)
            create = ("import os; from backend.team import TeamStore; s=TeamStore(os.environ['GF_SDR_DATA_DIR']+'/sdr.sqlite3');"
                      "s.db.execute(\"INSERT INTO leads(name,contact,contact_key,origin,target,phase,created,updated) "
                      "VALUES ('Cliente A','81999990000','81999990000','Inbound','B2C','need','x','x')\"); s.db.commit()")
            self.assertEqual(subprocess.run([sys.executable, '-c', create], cwd=ROOT, env=env, capture_output=True, text=True).returncode, 0)
            app_key = ROOT / 'private/backup.key'
            before = app_key.stat().st_mtime if app_key.exists() else None
            result = subprocess.run([shutil.which('bash'), 'deploy/backup.sh'], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            key = base / 'private/backup.key'
            self.assertTrue(key.exists())
            self.assertEqual((app_key.stat().st_mtime if app_key.exists() else None), before)  # chave do dono intocada
            [arquivo] = (base / 'backups').glob('sdr-*.sqlite3.gpg')
            plain = Path(tmp) / 'volta.sqlite3'
            subprocess.run([shutil.which('gpg'), '--batch', '--quiet', '--pinentry-mode', 'loopback', '--passphrase-file', str(key),
                            '-o', str(plain), '-d', str(arquivo)], check=True)
            names = subprocess.run([shutil.which('sqlite3'), str(plain), 'SELECT name FROM leads'], capture_output=True, text=True).stdout
            self.assertEqual(names.strip(), 'Cliente A')


if __name__ == '__main__':
    unittest.main()
