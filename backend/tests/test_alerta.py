"""Alerta de segurança por e-mail: limite, intervalo mínimo e envio sem rede real."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

from backend.security import due_alert

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def write_log(path, failures):
    lines = ['security ' + json.dumps({'at': (NOW - timedelta(minutes=5)).isoformat(), 'action': 'login',
                                        'outcome': 'denied'}) for _ in range(failures)]
    path.write_text('\n'.join(lines), encoding='utf-8')


class DueAlertTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.log, self.state = self.dir / 'security.log', self.dir / 'alerta-ultimo'

    def test_needs_the_limit_and_respects_the_cooldown(self):
        write_log(self.log, 4)
        self.assertIsNone(due_alert(self.log, self.state, now=NOW, limit=5))
        write_log(self.log, 5)
        self.assertEqual(due_alert(self.log, self.state, now=NOW, limit=5)['total'], 5)
        self.state.write_text(str((NOW - timedelta(hours=2)).timestamp()))
        self.assertIsNone(due_alert(self.log, self.state, now=NOW, limit=5))
        self.state.write_text(str((NOW - timedelta(hours=7)).timestamp()))
        self.assertIsNotNone(due_alert(self.log, self.state, now=NOW, limit=5))


class CommandTests(unittest.TestCase):
    def test_sends_one_mail_and_records_it(self):
        import ferramentas
        folder = Path(tempfile.mkdtemp())
        connection = MagicMock()
        env = {'GF_ALERT_EMAIL': 'dono@exemplo.test', 'GF_MAIL_FROM': 'painel@exemplo.test'}
        alerts = {'hours': 1, 'total': 6, 'counts': {'login': 5, 'mfa': 1}, 'last': NOW.isoformat()}
        with patch.dict(os.environ, env), patch('backend.connectors.Mail.smtp', return_value=connection), \
                patch('backend.security.due_alert', return_value=alerts), patch.object(ferramentas, 'ALERT_STATE', folder / 'ultimo'):
            ferramentas.alerta_seguranca(types.SimpleNamespace(teste=False))
        message = connection.send_message.call_args[0][0]
        self.assertEqual(message['To'], 'dono@exemplo.test')
        self.assertIn('6 falhas', message['Subject'])
        self.assertIn('5 senhas erradas', message.get_content())
        self.assertTrue((folder / 'ultimo').exists())

    def test_without_destination_or_smtp_it_explains_and_sends_nothing(self):
        import ferramentas
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(SystemExit) as stop:
            ferramentas.alerta_seguranca(types.SimpleNamespace(teste=True))
        self.assertIn('GF_ALERT_EMAIL', str(stop.exception))
