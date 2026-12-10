"""Additive migration; SQLite backup API, no destructive downgrade."""
from contextlib import closing
import json
from ..database import sqlite3, connect
from pathlib import Path
from .policy import Policy, iso

SQL = """
CREATE TABLE IF NOT EXISTS voice_migrations (version INTEGER PRIMARY KEY, applied TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_config (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_control (
 id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
 fault TEXT NOT NULL DEFAULT '', version_id INTEGER, test_call TEXT,
 last_owner INTEGER, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_versions (
 id INTEGER PRIMARY KEY, payload TEXT NOT NULL, approved_by INTEGER REFERENCES team_users(id),
 created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_previews (
 id TEXT PRIMARY KEY, actor_id INTEGER NOT NULL, payload TEXT NOT NULL, expires TEXT NOT NULL,
 campaign_id TEXT);
CREATE TABLE IF NOT EXISTS voice_campaigns (
 id TEXT PRIMARY KEY, actor_id INTEGER NOT NULL REFERENCES team_users(id), name TEXT NOT NULL,
 status TEXT NOT NULL, policy TEXT NOT NULL, version_id INTEGER NOT NULL REFERENCES voice_versions(id),
 is_test INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_tasks (
 id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES voice_campaigns(id),
 lead_id INTEGER NOT NULL REFERENCES leads(id), owner_id INTEGER NOT NULL REFERENCES team_users(id),
 phone TEXT NOT NULL, status TEXT NOT NULL, due TEXT NOT NULL, priority INTEGER NOT NULL DEFAULT 0,
 lease_owner TEXT, lease_until TEXT, failures INTEGER NOT NULL DEFAULT 0,
 reason TEXT NOT NULL DEFAULT '', created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS voice_due ON voice_tasks(status,due,priority);
CREATE UNIQUE INDEX IF NOT EXISTS voice_pending_phone ON voice_tasks(phone)
 WHERE status IN ('queued','leased','running','paused');
CREATE TABLE IF NOT EXISTS voice_calls (
 id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES voice_tasks(id),
 lead_id INTEGER NOT NULL REFERENCES leads(id), owner_id INTEGER NOT NULL REFERENCES team_users(id),
 phone TEXT NOT NULL, from_number TEXT NOT NULL, version_id INTEGER NOT NULL REFERENCES voice_versions(id),
 policy TEXT NOT NULL, model TEXT NOT NULL, voice TEXT NOT NULL,
 transcription_model TEXT NOT NULL DEFAULT 'gpt-transcribe', provider_sid TEXT UNIQUE,
 status TEXT NOT NULL DEFAULT 'creating', active INTEGER NOT NULL DEFAULT 1,
 counted INTEGER NOT NULL DEFAULT 1, seq INTEGER NOT NULL DEFAULT -1,
 created TEXT NOT NULL, ended TEXT, duration INTEGER NOT NULL DEFAULT 0,
 answered_by TEXT NOT NULL DEFAULT '', end_reason TEXT NOT NULL DEFAULT '',
 next_action TEXT NOT NULL DEFAULT '', callback_at TEXT, human_confirmed INTEGER NOT NULL DEFAULT 0,
 useful INTEGER NOT NULL DEFAULT 0, classification TEXT NOT NULL DEFAULT 'human_review',
 summary TEXT NOT NULL DEFAULT '', rationale TEXT NOT NULL DEFAULT '',
 stream_claimed INTEGER NOT NULL DEFAULT 0, stream_sid TEXT, stream_ended INTEGER NOT NULL DEFAULT 0,
 input_bytes INTEGER NOT NULL DEFAULT 0, output_bytes INTEGER NOT NULL DEFAULT 0,
 first_response_ms INTEGER, turn_latencies TEXT NOT NULL DEFAULT '[]',
 reserve_cents INTEGER NOT NULL DEFAULT 0, currency TEXT NOT NULL,
 provider_price TEXT, provider_currency TEXT, usage TEXT NOT NULL DEFAULT '{}',
 is_test INTEGER NOT NULL DEFAULT 0, test_verified INTEGER NOT NULL DEFAULT 0,
 test_fingerprint TEXT NOT NULL DEFAULT '', retained INTEGER NOT NULL DEFAULT 1);
CREATE UNIQUE INDEX IF NOT EXISTS voice_one_active ON voice_calls(active) WHERE active=1;
CREATE UNIQUE INDEX IF NOT EXISTS voice_one_phone ON voice_calls(phone) WHERE active=1;
CREATE INDEX IF NOT EXISTS voice_frequency ON voice_calls(phone,created,counted);
CREATE INDEX IF NOT EXISTS voice_owner_period ON voice_calls(owner_id,created,is_test);
CREATE TABLE IF NOT EXISTS voice_events (
 call_id TEXT NOT NULL REFERENCES voice_calls(id), event_key TEXT NOT NULL,
 kind TEXT NOT NULL, payload TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(call_id,event_key));
CREATE TABLE IF NOT EXISTS voice_transcripts (
 call_id TEXT NOT NULL REFERENCES voice_calls(id), item_id TEXT NOT NULL, role TEXT NOT NULL,
 text TEXT NOT NULL, interrupted INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL,
 PRIMARY KEY(call_id,item_id));
CREATE TABLE IF NOT EXISTS voice_evidence (
 call_id TEXT NOT NULL REFERENCES voice_calls(id), field TEXT NOT NULL, certainty TEXT NOT NULL,
 value TEXT NOT NULL, item_id TEXT NOT NULL, quote TEXT NOT NULL, created TEXT NOT NULL,
 PRIMARY KEY(call_id,field));
CREATE TABLE IF NOT EXISTS voice_tools (
 call_id TEXT NOT NULL REFERENCES voice_calls(id), tool_id TEXT NOT NULL, name TEXT NOT NULL,
 args_hash TEXT NOT NULL, status TEXT NOT NULL, result TEXT NOT NULL DEFAULT '{}',
 created TEXT NOT NULL, PRIMARY KEY(call_id,tool_id));
CREATE TABLE IF NOT EXISTS voice_offers (
 id TEXT PRIMARY KEY, call_id TEXT NOT NULL REFERENCES voice_calls(id), kind TEXT NOT NULL,
 payload TEXT NOT NULL, created TEXT NOT NULL, expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_calendar_actions (
 id TEXT PRIMARY KEY, call_id TEXT NOT NULL REFERENCES voice_calls(id), kind TEXT NOT NULL,
 payload TEXT NOT NULL, meeting_id INTEGER, status TEXT NOT NULL, result TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS voice_decisions (
 call_id TEXT PRIMARY KEY REFERENCES voice_calls(id), actor_id INTEGER NOT NULL REFERENCES team_users(id),
 classification TEXT NOT NULL, stage TEXT NOT NULL, reason TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_blocks (
 phone TEXT PRIMARY KEY, reason TEXT NOT NULL, call_id TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_suspensions (
 phone TEXT PRIMARY KEY, reason TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_audit (
 id INTEGER PRIMARY KEY, actor_id INTEGER, call_id TEXT, action TEXT NOT NULL,
 detail TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_leases (
 name TEXT PRIMARY KEY, owner TEXT NOT NULL, expires TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS voice_reassignment AFTER UPDATE OF user_id ON team_assignments
 WHEN NEW.user_id <> OLD.user_id BEGIN
 UPDATE voice_tasks SET status='cancelled',reason='Responsável alterado; selecione novamente.'
 WHERE lead_id=NEW.lead_id AND owner_id<>NEW.user_id AND status IN ('queued','paused','leased');
 UPDATE voice_calls SET next_action='human_review',end_reason='Responsável alterado durante a ligação.'
 WHERE lead_id=NEW.lead_id AND owner_id<>NEW.user_id AND active=1;
END;
CREATE TRIGGER IF NOT EXISTS voice_reassignment_replace AFTER INSERT ON team_assignments BEGIN
 UPDATE voice_tasks SET status='cancelled',reason='Responsável alterado; selecione novamente.'
 WHERE lead_id=NEW.lead_id AND owner_id<>NEW.user_id AND status IN ('queued','paused','leased');
END;
CREATE TRIGGER IF NOT EXISTS voice_user_disabled AFTER UPDATE OF active,permissions ON team_users BEGIN
 UPDATE voice_tasks SET status='paused',reason='Confira atividade e permissão do responsável.'
 WHERE owner_id=NEW.id AND status IN ('queued','leased');
END;
"""


def migrate(store, backup=True):
    existing = bool(store.db.execute("SELECT 1 FROM sqlite_master WHERE name='voice_migrations'").fetchone())
    if existing and store.db.execute("SELECT 1 FROM voice_migrations WHERE version=2").fetchone():
        return
    # Called after the application's pre-migration backup at startup. Also protect standalone use.
    root = Path(store.path).parent / "backups"
    root.mkdir(parents=True, exist_ok=True)
    dest = root / ("antes_voz_" + iso().replace(":", "").replace("+", "_") + ".sqlite3")
    if backup:
        with closing(connect(dest)) as target:
            store.db.backup(target)
    try:
        store.db.executescript("BEGIN IMMEDIATE;\n" + (SQL if not existing else ""))
        columns = {row[1] for row in store.db.execute("PRAGMA table_info(voice_calls)")}
        if "transcription_model" not in columns:
            store.db.execute("ALTER TABLE voice_calls ADD COLUMN transcription_model TEXT NOT NULL DEFAULT 'gpt-transcribe'")
        store.db.execute("INSERT OR IGNORE INTO voice_config VALUES (1,?)", (json.dumps(Policy().model_dump()),))
        store.db.execute("INSERT OR IGNORE INTO voice_control(id,updated) VALUES (1,?)", (iso(),))
        store.db.execute("INSERT OR IGNORE INTO voice_migrations VALUES (1,?)", (iso(),))
        store.db.execute("INSERT OR IGNORE INTO voice_migrations VALUES (2,?)", (iso(),))
        store.db.commit()
    except Exception:
        store.db.rollback()
        raise
