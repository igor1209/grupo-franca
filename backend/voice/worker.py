"""One durable dispatcher per installation; short leases, no global application lock."""
import threading
from datetime import timedelta

from .store import VoiceStore, uid, encode
from .policy import instant, iso, parse
from .providers import TwilioPhone, CreationError, check_realtime_capacity
from ..team import AccessError


class Worker:
    def __init__(self, path, provider_factory=TwilioPhone, env=None):
        self.path = path
        self.provider_factory = provider_factory
        self.env = env
        self.id = uid()

    def tick(self):
        repo = VoiceStore(self.path() if callable(self.path) else self.path, self.env)
        try:
            at = instant()
            with repo.atomic():
                lock = repo.db.execute("SELECT * FROM voice_leases WHERE name='dispatcher'").fetchone()
                if lock and lock["owner"] != self.id and lock["expires"] > iso(at):
                    return
                repo.db.execute("INSERT OR REPLACE INTO voice_leases VALUES ('dispatcher',?,?)",
                                (self.id, iso(at + timedelta(seconds=45))))
            active = repo.db.execute("SELECT * FROM voice_calls WHERE active=1 LIMIT 1").fetchone()
            if active:
                call = dict(active)
                # Allow the creating process to receive the immediate result/callback.
                if call["status"] == "creating" and at - parse(call["created"]) < timedelta(seconds=30):
                    return
                provider = self.provider_factory(repo.env)
                try:
                    if call["provider_sid"]:
                        remote = provider.fetch(call["provider_sid"])
                        repo.apply_event(call["id"], "reconcile:" + remote["status"], remote["status"], remote)
                    else:
                        candidates = provider.candidates(call)
                        with repo.db:
                            repo.db.execute("UPDATE voice_calls SET status='unknown',next_action='human_review',end_reason='Criação incerta. Confira o provedor e associe o SID; não rediscaremos.' WHERE id=?", (call["id"],))
                            repo.db.execute("INSERT OR IGNORE INTO voice_events VALUES (?,?,?,?,?)",
                                (call["id"], "uncertain_checked", "reconciliation", encode({"candidate_sids": [c["sid"] for c in candidates]}), iso()))
                except Exception:
                    repo.fault("Não foi possível reconciliar a ligação. Confira o provedor; novas chamadas estão bloqueadas.")
                return
            repo.cleanup()
            # Provider price is commonly available only after the terminal webhook.
            # Keep reservations unchanged: phone cost alone is not the total AI cost.
            if not repo.readiness()["missing"]:
                priced = repo.db.execute("""SELECT c.* FROM voice_calls c WHERE c.active=0 AND c.counted=1
                    AND c.provider_sid IS NOT NULL AND c.provider_price IS NULL AND c.ended<?
                    AND NOT EXISTS (SELECT 1 FROM voice_events e WHERE e.call_id=c.id AND e.kind='cost_check' AND e.created>?)
                    ORDER BY c.ended DESC LIMIT 1""", (iso(at - timedelta(seconds=60)), iso(at - timedelta(minutes=5)))).fetchone()
                if priced:
                    try:
                        remote = self.provider_factory(repo.env).fetch(priced["provider_sid"])
                        with repo.db:
                            repo.db.execute("UPDATE voice_calls SET provider_price=?,provider_currency=? WHERE id=?",
                                            (remote.get("price"), remote.get("price_unit"), priced["id"]))
                    except Exception:  # noqa: S110
                        pass
                    finally:
                        with repo.db:
                            repo.db.execute("INSERT OR IGNORE INTO voice_events VALUES (?,?,?,?,?)",
                                            (priced["id"], "cost:" + iso(at), "cost_check", "{}", iso(at)))
            task = repo.claim(self.id)
            if not task:
                return
            try:
                call = repo.begin_call(task, self.id)
            except (ValueError, AccessError):
                with repo.db:
                    repo.db.execute("UPDATE voice_tasks SET status='cancelled',reason='Permissão ou cadastro alterado antes da discagem.' WHERE id=?", (task,))
                return
            if not call:
                return
            try:
                check_realtime_capacity(call, repo.version(call["version_id"])["content"], repo.env)
            except Exception:
                repo.failed_create(call["id"], "configuration")
                repo.fault("A IA de voz não confirmou disponibilidade. Nenhuma chamada foi solicitada; revise o serviço antes de retomar.")
                return
            campaign = None
            try:
                repo.actor_for_call(call["id"])
                campaign = repo.db.execute("SELECT c.status FROM voice_campaigns c JOIN voice_tasks t ON t.campaign_id=c.id WHERE t.id=?", (call["task_id"],)).fetchone()
                if campaign["status"] != "active" or (not call["is_test"] and not repo.control()["enabled"]):
                    raise ValueError("Dispatch paused")
            except (ValueError, AccessError):
                with repo.db:
                    repo.db.execute("UPDATE voice_calls SET active=0,counted=0,reserve_cents=0,status='canceled',ended=?,end_reason='Discagem suspensa antes de solicitar telefonia.' WHERE id=?", (iso(), call["id"]))
                    repo.db.execute("UPDATE voice_tasks SET status=?,reason='Discagem suspensa antes de solicitar telefonia.' WHERE id=?", ("cancelled" if campaign and campaign["status"] == "cancelled" else "queued" if campaign else "review", call["task_id"]))
                return
            provider = self.provider_factory(repo.env)
            try:
                sid = provider.create(call)
                repo.bind_sid(call["id"], sid)
            except CreationError as exc:
                repo.failed_create(call["id"], exc.category)
            except Exception:
                repo.failed_create(call["id"], "unknown")
        finally:
            with repo.db:
                repo.db.execute("DELETE FROM voice_leases WHERE name='dispatcher' AND owner=?", (self.id,))
            repo.close()

    def run(self, stop: threading.Event):
        from .config import TELEPHONY_HOLD
        if TELEPHONY_HOLD:
            return  # No polling of providers or dispatch in this browser-only release.
        while not stop.wait(2):
            try:
                self.tick()
            except Exception:
                # No credentials/provider exception bodies in logs.
                try:
                    repo = VoiceStore(self.path() if callable(self.path) else self.path, self.env)
                    repo.fault("Falha no processamento da fila. Peça ao gerente para revisar antes de retomar.")
                    repo.close()
                except Exception:  # noqa: S110
                    pass
