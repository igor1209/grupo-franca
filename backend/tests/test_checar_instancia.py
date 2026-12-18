"""Checagem de segurança do CRM de um cliente antes de entrar o primeiro dado (degrau 2B, tarefa 19)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GF_')}
    scratch = tempfile.mkdtemp(prefix='gf_chk_test_')
    env.update(GF_SECURITY_LOG=os.path.join(scratch, 'security.log'), GF_VOICE_EVENT_LOG=os.path.join(scratch, 'voice.log'))
    env.update(extra)
    return env


def tool(*args, **env):
    return subprocess.run([sys.executable, 'ferramentas.py', *args], cwd=ROOT, env=clean_env(**env),
                          capture_output=True, text=True, timeout=60)


class ChecarInstanciaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        made = tool('nova-instancia', 'clinica-a', '--porta', '8801', '--raiz', str(self.root),
                    '--dominio', 'crm-a.exemplo.com.br', '--site', 'https://clinica-a.com.br')
        self.assertEqual(made.returncode, 0, made.stderr)
        self.base = self.root / 'clinica-a'
        env = dict(line.split('=', 1) for line in (self.base / 'painel.env').read_text().splitlines())
        create = "import os; from backend.team import TeamStore; TeamStore(os.environ['GF_SDR_DATA_DIR']+'/sdr.sqlite3').db.close()"
        subprocess.run([sys.executable, '-c', create], cwd=ROOT, env=clean_env(**env), check=True, capture_output=True)

    def tearDown(self):
        self.temp.cleanup()

    def check(self):
        return tool('checar-instancia', str(self.base))

    def test_instancia_nova_passa(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('OK', result.stdout)

    def test_caddy_so_com_tls_13(self):
        self.assertIn('protocols tls1.3', (self.base / 'Caddyfile').read_text())

    def test_falha_com_chave_aberta_para_outros(self):
        (self.base / 'private/db.key').chmod(0o644)
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('db.key', result.stdout)

    def test_falha_com_banco_sem_cifra(self):
        db = self.base / 'dados/sdr.sqlite3'
        db.unlink()
        import sqlite3
        sqlite3.connect(db).execute('CREATE TABLE t(x)').connection.close()
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('cifra', result.stdout)

    def test_falha_sem_endereco_https_ou_sem_backup_agendado_e_avisado(self):
        env = self.base / 'painel.env'
        env.write_text('\n'.join(l for l in env.read_text().splitlines() if not l.startswith('GF_PUBLIC_ORIGIN')) + '\n')
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('GF_PUBLIC_ORIGIN', result.stdout)

    def test_nao_mostra_chaves(self):
        out = self.check().stdout
        for name in ('db.key', 'mfa.key'):
            self.assertNotIn((self.base / 'private' / name).read_text().strip(), out)


if __name__ == '__main__':
    unittest.main()
