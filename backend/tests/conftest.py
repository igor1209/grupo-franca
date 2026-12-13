"""Keep automated runs out of the operator's real diagnostics.

backend.voice.live opens the event log at import time. Without this, each test
run appended synthetic sessions to diagnostics/voice_events.log and buried the
measurements from real voice sessions. The variable must be set before that import.
"""
import os
import tempfile

os.environ.setdefault("GF_VOICE_EVENT_LOG",
                      os.path.join(tempfile.mkdtemp(prefix="gf_voice_test_"), "voice_events.log"))

os.environ.setdefault("GF_SECURITY_LOG",
                      os.path.join(tempfile.mkdtemp(prefix="gf_sec_test_"), "security.log"))

# Test databases stay unencrypted unless a test sets its own key (the real private/db.key never applies).
os.environ["GF_DB_KEY_FILE"] = os.path.join(tempfile.mkdtemp(prefix="gf_db_test_"), "sem-chave")
import backend.database
backend.database.DEFAULT_KEY_FILE = backend.database.Path(os.environ["GF_DB_KEY_FILE"])

# MFA fail-closed vale em produção. Nos testes, quem precisa do MFA define a própria chave de teste
# (patch.dict em GF_SECURITY_MFA_KEY) e quem testa o bloqueio liga REQUIRED com patch.object.
import backend.mfa
backend.mfa.REQUIRED = False
