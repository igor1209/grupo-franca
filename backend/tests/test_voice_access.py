"""Gate for browser voice sessions, configuration status and telephony hold (no paid session)."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.voice import live
from backend.voice.config import OPENING, configuration_status
from backend.voice.store import VoiceStore
from backend.voice.worker import Worker

CONTENT = {"opening": OPENING, "knowledge": "Base aprovada de teste: aquisição de clientes.",
           "fit_terms": ["clientes"], "exclusion_terms": ["sem empresa"]}


class VoiceAccessTests(unittest.TestCase):
    def test_browser_configuration_requires_only_openai_key_and_never_exposes_it(self):
        absent = configuration_status({})
        secret = "offline-example-secret"
        browser_only = configuration_status({"GF_VOICE_OPENAI_API_KEY": secret})
        self.assertEqual(absent["GF_VOICE_OPENAI_API_KEY"], "ausente")
        self.assertEqual(browser_only["GF_VOICE_OPENAI_API_KEY"], "configurada")
        self.assertEqual(browser_only["GF_VOICE_TWILIO_ACCOUNT_SID"], "ausente")
        self.assertNotIn(secret, str(browser_only))

    def test_local_listing_separates_browser_key_from_telephone_readiness(self):
        from backend.voice.api import install
        from fastapi import Request
        app = FastAPI()
        @app.middleware("http")
        async def user(request: Request, call_next):
            request.state.user = {"id": 1}
            return await call_next(request)
        install(app, lambda: self.path)
        with TestClient(app) as client, patch.dict(os.environ, {}, clear=True):
            absent = client.get("/api/voice").json()
            self.assertEqual(absent["configuration_status"]["GF_VOICE_OPENAI_API_KEY"], "ausente")
            self.assertTrue(absent["telephony_hold"])
            with patch.dict(os.environ, {"GF_VOICE_OPENAI_API_KEY": "offline-only-secret"}):
                present = client.get("/api/voice").json()
        self.assertEqual(present["configuration_status"]["GF_VOICE_OPENAI_API_KEY"], "configurada")
        self.assertEqual(present["configuration_status"]["GF_VOICE_TWILIO_ACCOUNT_SID"], "ausente")
        self.assertNotIn("offline-only-secret", json.dumps(present))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "sdr.sqlite3"
        repo = VoiceStore(self.path, {})
        uid = repo.base.setup("Test.Manager.2030")
        self.cookie = repo.base.session(uid)
        repo.save_version(repo.user(uid), CONTENT, True)
        repo.startup()
        repo.close()

    def tearDown(self):
        self.temp.cleanup()

    def test_snapshot_is_read_only_and_reuses_approved_version(self):
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.assertEqual(live.snapshot(self.path, self.cookie)["content"], CONTENT)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), before)
        with self.assertRaises(ValueError):
            live.snapshot(self.path, "invalid")

    def test_idle_session_cannot_start_voice_but_active_stream_can_finish(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE team_sessions SET idle_expires=0')
        with self.assertRaises(ValueError):
            live.snapshot(self.path, self.cookie)
        self.assertEqual(live.snapshot(self.path, self.cookie, enforce_idle=False)['content'], CONTENT)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM team_sessions')
        with self.assertRaises(ValueError):
            live.snapshot(self.path, self.cookie, enforce_idle=False)

    def test_voice_requires_manager_mfa_when_server_key_is_enabled(self):
        import base64
        key=base64.urlsafe_b64encode(bytes(range(32))).decode()
        with patch.dict(os.environ,{'GF_SECURITY_MFA_KEY':key}):
            with self.assertRaises(ValueError):
                live.snapshot(self.path,self.cookie)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('UPDATE team_sessions SET mfa_verified=1')
            self.assertEqual(live.snapshot(self.path,self.cookie)['content'],CONTENT)

    def test_enabled_operation_or_changed_permissions_rejected(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE voice_control SET enabled=1")
        with self.assertRaises(ValueError):
            live.snapshot(self.path, self.cookie)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE voice_control SET enabled=0")
            db.execute("UPDATE team_users SET role='seller',permissions='[]'")
        with self.assertRaises(ValueError):
            live.snapshot(self.path, self.cookie)

    def test_missing_approval_rejected(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE voice_control SET version_id=NULL")
        with self.assertRaises(ValueError):
            live.snapshot(self.path, self.cookie)

    def test_voice_diagnostics_redact_api_credentials(self):
        with patch.object(live, "environment", return_value={
                "GF_VOICE_OPENAI_API_KEY": "sk-proj-super-secret-value"}):
            diagnostic = live.safe_diagnostic(RuntimeError(
                "Authorization: Bearer sk-proj-super-secret-value was rejected"))
        self.assertNotIn("sk-proj-super-secret-value", diagnostic)
        self.assertNotIn("Bearer sk-proj-super-secret-value", diagnostic)
        self.assertIn("redigido", diagnostic)

    def test_invalid_api_key_has_actionable_message_without_echoing_secret(self):
        diagnostic = live.safe_diagnostic(RuntimeError(
            "received 3000 invalid_request_error.invalid_api_key; example-secret"))
        self.assertIn("chave da API", diagnostic)
        self.assertIn("invalid_api_key", diagnostic)
        self.assertNotIn("example-secret", diagnostic)

    def test_telephone_activation_and_campaign_start_are_blocked(self):
        from backend.voice.api import install
        from fastapi import Request
        app=FastAPI()
        @app.middleware("http")
        async def user(request: Request, call_next):
            request.state.user={"id":1}
            return await call_next(request)
        install(app,lambda:self.path)
        with TestClient(app) as client:
            for route,data in [("activation",{"enabled":True}),("campaign",{"id":"unused","operation":"start"}),
                               ("task",{"id":"unused","operation":"resume"})]:
                response=client.post("/api/voice/"+route,json=data)
                self.assertEqual(response.status_code,400)
            listing=client.get("/api/voice").json()
            self.assertTrue(listing["telephony_hold"])
            self.assertFalse(listing["readiness"]["enabled"])

    def test_telephone_worker_cannot_start_in_this_release(self):
        import threading
        worker=Worker("unused")
        with patch.object(worker,"tick") as tick:
            worker.run(threading.Event())
            tick.assert_not_called()


if __name__ == "__main__":
    unittest.main()
