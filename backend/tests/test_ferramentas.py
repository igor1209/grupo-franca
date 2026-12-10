"""Offline diagnostics (ferramentas.py), with provider doubles."""
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from ferramentas import diagnose


class DiagnosticTests(unittest.TestCase):
    def test_offline_diagnostic_makes_no_network_and_hides_secret_values(self):
        secret = "offline-only-secret-never-print"
        with patch("backend.voice.providers.TwilioPhone") as phone, patch("backend.voice.providers.check_realtime_capacity") as realtime:
            report = diagnose({"GF_VOICE_OPENAI_API_KEY": secret}, False)
            phone.assert_not_called()
            realtime.assert_not_called()
        self.assertEqual(report["calls_created"], 0)
        self.assertNotIn(secret, json.dumps(report))

    def test_online_diagnostic_uses_only_read_requests_and_session_probe(self):
        env = {"GF_VOICE_TWILIO_ACCOUNT_SID": "AC" + "1" * 32, "GF_VOICE_TWILIO_AUTH_TOKEN": "offline-token",
               "GF_VOICE_OPENAI_API_KEY": "offline-key", "GF_VOICE_FROM": "+551130001000", "GF_VOICE_PUBLIC_URL": "https://voice.example.test"}
        with patch("backend.voice.providers.TwilioPhone") as phone, patch("backend.voice.providers.check_realtime_capacity") as realtime, patch("ferramentas.urlopen", side_effect=HTTPError(env["GF_VOICE_PUBLIC_URL"], 405, "Method", {}, None)):
            client = phone.return_value.client
            client.api.accounts.return_value.fetch.return_value.status = "active"
            client.incoming_phone_numbers.list.return_value = [object()]
            report = diagnose(env, True)
            self.assertTrue(report["twilio_origin_found"])
            self.assertEqual(report["public_https_status"], 405)
            realtime.assert_called_once()
            client.calls.create.assert_not_called()
        self.assertEqual(report["events_created"], 0)
        self.assertNotIn("offline-token", json.dumps(report))


class KeyWriterTests(unittest.TestCase):
    def test_key_is_saved_private_and_invalid_values_save_nothing(self):
        import stat
        import tempfile
        from pathlib import Path
        import ferramentas
        from backend import security
        with tempfile.TemporaryDirectory() as folder:
            private = Path(folder) / "private"
            with patch.object(security, "PRIVATE_DIR", private), patch.object(ferramentas.sys.stdin, "isatty", return_value=True):
                with patch("getpass.getpass", return_value="curta"), self.assertRaises(SystemExit):
                    ferramentas.chave(None)
                self.assertFalse((private / "openai.key").exists())
                with patch.dict(os.environ, {}, clear=True), patch("getpass.getpass", return_value="sk-" + "c" * 30):
                    ferramentas.chave(None)
                mode = stat.S_IMODE((private / "openai.key").stat().st_mode)
                self.assertEqual(mode, 0o600)
                self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o700)
                self.assertEqual((private / "openai.key").read_text().strip(), "sk-" + "c" * 30)


class DatabaseCheckTests(unittest.TestCase):
    def test_every_permission_the_platform_grants_is_recognized(self):
        import tempfile
        from pathlib import Path
        import ferramentas
        from backend import whatsapp
        from backend.team import TeamStore
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sdr.sqlite3"
            store = TeamStore(path)
            whatsapp.schema(store)
            store.setup("Test.Manager.2030")  # the first manager receives every permission
            store.db.commit()
            store.db.close()
            checks = {item["check"]: item["status"] for item in ferramentas.verify(path)}
        self.assertEqual(checks.get("Permissões reconhecidas"), "ok")
