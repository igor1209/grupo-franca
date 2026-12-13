"""Durable voice queue and authorization. No network while holding a transaction."""
from contextlib import contextmanager
from datetime import timedelta
import hashlib
import json
import uuid

from ..team import TeamStore, AccessError, allowed
from ..core import stamp
from .config import AgentVersion, config_errors, environment, financial_errors, settings, test_phones
from .migration import migrate
from .policy import Policy, TERMINAL, STATES, ZONE, instant, iso, parse, phone, permitted, next_window, retry_at, day_start


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def uid():
    return uuid.uuid4().hex


class VoiceStore:
    def __init__(self, path, env=None):
        self.base = TeamStore(path)
        self.db = self.base.db
        self.env = environment() if env is None else env
        migrate(self.base)

    def close(self):
        self.db.close()

    @contextmanager
    def atomic(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def user(self, user, permission="voice"):
        actor = user["id"] if isinstance(user, dict) else user
        row = self.db.execute("SELECT * FROM team_users WHERE id=? AND active=1", (actor,)).fetchone()
        if not row or row["must_change"]:
            raise AccessError("Acesso indisponível. Entre novamente ou peça revisão ao gerente.")
        result = self.base.public_user(row)
        if permission == "manager":
            if result["role"] != "manager":
                raise AccessError("Esta configuração é exclusiva do gerente.")
        elif permission and not allowed(result, permission):
            raise AccessError("Seu perfil não tem permissão para ligações. Peça ao gerente.")
        return result

    def scoped_call(self, user, cid, permission="voice"):
        user = self.user(user, permission)
        call = self.call(cid)
        if not call:
            raise ValueError("Ligação não encontrada.")
        self.base.require_lead(user, call["lead_id"])
        return call

    def actor_for_call(self, cid, permission="voice", allow_blocked=False):
        call = self.call(cid)
        if not call or not call["active"] or call["stream_ended"]:
            raise AccessError("A ligação não está ativa.")
        user = self.user(call["owner_id"], permission)
        assignment = self.db.execute("SELECT user_id FROM team_assignments WHERE lead_id=?", (call["lead_id"],)).fetchone()
        if not assignment or assignment[0] != call["owner_id"]:
            raise AccessError("Responsável alterado. Encaminhe para revisão.")
        lead = self.base.lead(call["lead_id"])
        if phone(lead["contact"]) != call["phone"]:
            raise AccessError("O telefone do cadastro mudou. Encaminhe para revisão.")
        if not allow_blocked and (lead["blocked"] or self.db.execute("SELECT 1 FROM voice_blocks WHERE phone=?", (call["phone"],)).fetchone()):
            raise AccessError("Telefone bloqueado. Encerre a conversa.")
        return call, user, lead

    def audit(self, action, actor=None, cid=None, detail=None):
        self.db.execute("INSERT INTO voice_audit(actor_id,call_id,action,detail,created) VALUES (?,?,?,?,?)",
                        (actor, cid, action, encode(detail or {}), iso()))

    def policy(self):
        return Policy.model_validate_json(self.db.execute("SELECT payload FROM voice_config WHERE id=1").fetchone()[0])

    def control(self):
        return dict(self.db.execute("SELECT * FROM voice_control WHERE id=1").fetchone())

    def version(self, vid=None):
        row = self.db.execute("SELECT * FROM voice_versions WHERE id=?", (vid or self.control()["version_id"],)).fetchone()
        return {**dict(row), "content": json.loads(row["payload"])} if row else None

    def fingerprint(self):
        return digest({"settings": settings(self.env), "policy": self.policy().model_dump(),
                       "version_id": self.control()["version_id"]})

    def readiness(self):
        cfg, policy, control = settings(self.env), self.policy(), self.control()
        missing = config_errors(self.env) + financial_errors(policy)
        if self.db.execute("SELECT 1 FROM voice_calls WHERE counted=1 AND created>=? AND currency<>? LIMIT 1",
                           (iso(day_start(instant())), policy.currency)).fetchone():
            missing.append("Há reservas de orçamento em outra moeda hoje. Preserve a moeda ou aguarde o próximo dia.")
        version = self.version()
        if not version or not version["approved_by"]:
            missing.append("Cadastre e aprove o roteiro, a base comercial e os critérios.")
        if control["fault"]:
            missing.append(control["fault"])
        test = self.call(control["test_call"]) if control["test_call"] else None
        verified = bool(test and test["test_verified"] and test["test_fingerprint"] == self.fingerprint())
        state = "not_configured" if not any(self.env.values()) else "incomplete"
        if control["fault"]:
            state = "failed"
        elif not missing:
            state = "active" if control["enabled"] and verified else ("paused" if verified else "ready_for_test")
        return {"state": state, "missing": missing, "test_verified": verified,
                "enabled": bool(control["enabled"]), "from_number": cfg["from_number"],
                "policy": policy.model_dump(), "version_id": control["version_id"],
                "model": cfg["model"], "voice": cfg["voice"]}

    def save_policy(self, user, payload):
        user = self.user(user, "manager")
        policy = Policy.model_validate(payload)
        with self.atomic():
            self.db.execute("UPDATE voice_config SET payload=? WHERE id=1", (encode(policy.model_dump()),))
            self.db.execute("UPDATE voice_control SET enabled=0,test_call=NULL,updated=? WHERE id=1", (iso(),))
            self.audit("policy_saved", user["id"])
        return {"ok": True}

    def save_version(self, user, payload, approved):
        user = self.user(user, "manager")
        version = AgentVersion.model_validate(payload)
        if approved is not True or len(version.knowledge.strip()) < 30 or not version.fit_terms:
            raise ValueError("Aprove explicitamente a base e informe critérios concretos de compatibilidade.")
        if "assistente virtual" not in version.opening.lower() or "grupo frança" not in version.opening.lower():
            raise ValueError("A abertura deve identificar o assistente virtual do Grupo França.")
        if any(not v.strip() or len(v) > 100 for v in version.fit_terms + version.exclusion_terms):
            raise ValueError("Use critérios de 1 a 100 caracteres.")
        with self.atomic():
            vid = self.db.execute("INSERT INTO voice_versions(payload,approved_by,created) VALUES (?,?,?)",
                                  (encode(version.model_dump()), user["id"], iso())).lastrowid
            self.db.execute("UPDATE voice_control SET version_id=?,enabled=0,test_call=NULL,updated=? WHERE id=1", (vid, iso()))
            self.audit("version_approved", user["id"], detail={"version_id": vid})
        return {"ok": True, "version_id": vid}

    def startup(self):
        with self.atomic():
            self.db.execute("UPDATE voice_control SET enabled=0,updated=? WHERE id=1", (iso(),))
            self.db.execute("UPDATE voice_campaigns SET status='paused' WHERE status='active'")
            self.db.execute("UPDATE voice_tasks SET status='paused',reason='Reinício: confirme novamente o teste.' WHERE status IN ('queued','leased') AND campaign_id IN (SELECT id FROM voice_campaigns WHERE is_test=1)")
            self.audit("startup_paused")

    def activate(self, user, enabled):
        user = self.user(user, "manager")
        if type(enabled) is not bool:
            raise ValueError("Informe se deseja ativar ou pausar.")
        ready = self.readiness()
        if enabled and (ready["missing"] or not ready["test_verified"]):
            raise ValueError("Operação bloqueada. Conclua configuração, aprovação e validação do teste controlado.")
        with self.atomic():
            if enabled and self.db.execute("SELECT 1 FROM voice_calls WHERE active=1").fetchone():
                raise ValueError("Aguarde a reconciliação da ligação em andamento.")
            self.db.execute("UPDATE voice_control SET enabled=?,updated=? WHERE id=1", (int(enabled), iso()))
            self.audit("activated" if enabled else "paused", user["id"])
        return {"ok": True}

    def clear_fault(self, user):
        user = self.user(user, "manager")
        with self.atomic():
            self.db.execute("UPDATE voice_control SET enabled=0,fault='',test_call=NULL,updated=? WHERE id=1", (iso(),))
            self.audit("fault_reviewed", user["id"])
        return {"ok": True}

    def fault(self, message):
        with self.db:
            self.db.execute("UPDATE voice_control SET enabled=0,fault=?,updated=? WHERE id=1", (message, iso()))
            self.audit("operation_fault", detail={"reason": message})

    def validate_lead(self, lid, actor, expected=None):
        self.base.require_lead(actor, lid)
        lead = self.base.lead(lid)
        assignment = self.db.execute("SELECT user_id FROM team_assignments WHERE lead_id=?", (lid,)).fetchone()
        if not assignment:
            raise ValueError("Atribua um responsável antes de selecionar.")
        owner = self.user(assignment[0])
        number = phone(lead["contact"])
        if self.db.execute("SELECT 1 FROM voice_suspensions WHERE phone=?", (number,)).fetchone():
            raise ValueError("Número inválido confirmado pelo provedor. Corrija o telefone antes de selecionar novamente.")
        if expected and (expected["owner_id"] != owner["id"] or expected["phone"] != number):
            raise ValueError("Carteira ou telefone alterado; selecione o contato novamente.")
        if lead["blocked"] or self.db.execute("SELECT 1 FROM voice_blocks WHERE phone=?", (number,)).fetchone():
            raise ValueError("Telefone bloqueado para contato.")
        # A block on a legacy duplicate must also protect all normalized forms.
        for row in self.db.execute("SELECT contact FROM leads WHERE blocked=1"):
            try:
                if phone(row[0]) == number:
                    raise AccessError("Telefone bloqueado em outro cadastro.")
            except ValueError:
                continue
        if lead["paused"] or self.base.stage(lead) not in ("new", "contacted", "qualified"):
            raise ValueError("Contato pausado ou em etapa sem discagem automática.")
        return {"lead_id": lid, "owner_id": owner["id"], "owner": owner["name"],
                "name": lead["name"] or lead["company"], "phone": number}

    def preview(self, user, ids, is_test=False):
        user = self.user(user, "manager" if is_test else "voice")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 100 or any(type(i) is not int for i in ids):
            raise ValueError("Selecione de 1 a 100 contatos.")
        if is_test and len(ids) != 1 and (len(ids) > 5 or not self.readiness()["test_verified"]):
            raise ValueError("Valide primeiro uma chamada controlada. Depois, selecione até cinco telefones autorizados.")
        if not self.version():
            raise ValueError("O gerente precisa aprovar a primeira versão do agente.")
        selected, rejected, numbers = [], [], set()
        for lid in dict.fromkeys(ids):
            try:
                entry = self.validate_lead(lid, user)
                if entry["phone"] in numbers or self.db.execute("SELECT 1 FROM voice_tasks WHERE phone=? AND status IN ('queued','leased','running','paused')", (entry["phone"],)).fetchone():
                    raise ValueError("Telefone já selecionado ou com sequência pendente.")
                if is_test and entry["phone"] not in test_phones(self.env):
                    raise ValueError("Telefone fora da lista de testes do servidor.")
                numbers.add(entry["phone"])
                selected.append(entry)
            except (ValueError, AccessError) as exc:
                rejected.append({"lead_id": lid, "reason": str(exc)})
        if not selected:
            return {"items": [], "rejected": rejected}
        payload = {"items": selected, "policy": self.policy().model_dump(), "version_id": self.control()["version_id"],
                   "fingerprint": self.fingerprint(), "is_test": is_test, "from_number": settings(self.env)["from_number"]}
        key = uid()
        with self.db:
            self.db.execute("DELETE FROM voice_previews WHERE expires<? AND campaign_id IS NULL", (iso(),))
            self.db.execute("INSERT INTO voice_previews(id,actor_id,payload,expires) VALUES (?,?,?,?)",
                            (key, user["id"], encode(payload), iso(instant() + timedelta(minutes=10))))
        return {**payload, "preview_id": key, "rejected": rejected}

    def enqueue(self, user, preview_id, confirmed, name="Discagem selecionada"):
        user = self.user(user)
        if confirmed is not True:
            raise ValueError("Revise e confirme a seleção para incluir na fila.")
        with self.atomic():
            preview = self.db.execute("SELECT * FROM voice_previews WHERE id=? AND actor_id=?", (preview_id, user["id"])).fetchone()
            if not preview:
                raise ValueError("Seleção não encontrada. Revise os contatos.")
            if preview["campaign_id"]:
                return {"ok": True, "campaign_id": preview["campaign_id"]}
            data = json.loads(preview["payload"])
            if preview["expires"] < iso() or data["fingerprint"] != self.fingerprint():
                raise ValueError("Seleção expirada ou política alterada. Revise novamente.")
            if data["is_test"]:
                self.user(user, "manager")
                if self.readiness()["missing"]:
                    raise ValueError("Conclua a configuração antes do teste controlado.")
            for item in data["items"]:
                self.validate_lead(item["lead_id"], user, item)
                if data["is_test"] and item["phone"] not in test_phones(self.env):
                    raise ValueError("Telefone removido da lista de testes.")
            cid, moment = uid(), iso()
            self.db.execute("INSERT INTO voice_campaigns VALUES (?,?,?,?,?,?,?,?)",
                            (cid, user["id"], str(name).strip()[:100] or "Discagem selecionada", "draft",
                             encode(data["policy"]), data["version_id"], int(data["is_test"]), moment))
            for item in data["items"]:
                self.db.execute("""INSERT INTO voice_tasks(id,campaign_id,lead_id,owner_id,phone,status,due,created)
                    VALUES (?,?,?,?,?,'queued',?,?)""",
                    (uid(), cid, item["lead_id"], item["owner_id"], item["phone"], moment, moment))
            self.db.execute("UPDATE voice_previews SET campaign_id=? WHERE id=?", (cid, preview_id))
            self.audit("selection_confirmed", user["id"], detail={"campaign_id": cid, "count": len(data["items"]), "test": data["is_test"]})
        return {"ok": True, "campaign_id": cid}

    def task_control(self, user, tid, operation):
        user = self.user(user)
        if operation not in ("pause", "resume", "cancel"):
            raise ValueError("Controle de fila inválido.")
        with self.atomic():
            row = self.db.execute("SELECT * FROM voice_tasks WHERE id=?", (tid,)).fetchone()
            if not row:
                raise ValueError("Item não encontrado.")
            self.base.require_lead(user, row["lead_id"])
            if row["status"] not in ("queued", "paused", "leased"):
                raise ValueError("Este item já iniciou ou encerrou. Encerrar uma ligação é uma ação separada.")
            if operation == "resume":
                self.validate_lead(row["lead_id"], user, dict(row))
                if not self.db.execute("SELECT 1 FROM voice_campaigns WHERE id=? AND status='active'", (row["campaign_id"],)).fetchone():
                    raise ValueError("O lote foi cancelado ou pausado.")
            status = {"pause": "paused", "resume": "queued", "cancel": "cancelled"}[operation]
            self.db.execute("UPDATE voice_tasks SET status=?,lease_owner=NULL,lease_until=NULL,reason=? WHERE id=?",
                            (status, "Ação do operador.", tid))
            self.audit("task_" + operation, user["id"], detail={"task_id": tid})
        return {"ok": True}

    def cancel_campaign(self, user, cid):
        user = self.user(user)
        with self.atomic():
            row = self.db.execute("SELECT * FROM voice_campaigns WHERE id=?", (cid,)).fetchone()
            if not row or (user["role"] != "manager" and row["actor_id"] != user["id"]):
                raise AccessError("Lote indisponível para esta conta.")
            # Cancel only the original portfolio; reassigned tasks were already invalidated.
            self.db.execute("UPDATE voice_campaigns SET status='cancelled' WHERE id=?", (cid,))
            self.db.execute("UPDATE voice_tasks SET status='cancelled',reason='Lote cancelado.' WHERE campaign_id=? AND status IN ('queued','leased','paused')", (cid,))
            self.audit("campaign_cancelled", user["id"], detail={"campaign_id": cid})
        return {"ok": True}

    def campaign_control(self, user, cid, operation):
        user = self.user(user)
        if operation not in ("start", "pause", "end"):
            raise ValueError("Controle de campanha inválido.")
        if operation == "end":
            return self.cancel_campaign(user, cid)
        with self.atomic():
            campaign = self.db.execute("SELECT * FROM voice_campaigns WHERE id=?", (cid,)).fetchone()
            if not campaign or (user["role"] != "manager" and campaign["actor_id"] != user["id"]):
                raise AccessError("Campanha indisponível para esta conta.")
            if campaign["status"] in ("cancelled", "completed"):
                raise ValueError("Campanha encerrada. Crie uma nova seleção para voltar a discar.")
            if operation == "start":
                if self.readiness()["missing"]:
                    raise ValueError("Conclua a configuração e aprovação do gerente antes de iniciar.")
                if campaign["version_id"] != self.control()["version_id"] or campaign["policy"] != encode(self.policy().model_dump()):
                    raise ValueError("Roteiro ou política mudou. Revise uma nova seleção.")
                pending = self.db.execute("SELECT * FROM voice_tasks WHERE campaign_id=? AND status IN ('queued','leased','paused')", (cid,)).fetchall()
                if not pending:
                    raise ValueError("Campanha sem itens pendentes para iniciar.")
                if campaign["is_test"] and self.db.execute("SELECT count(*) FROM voice_tasks WHERE campaign_id=?", (cid,)).fetchone()[0] > 1 and not self.readiness()["test_verified"]:
                    raise ValueError("Valide primeiro uma chamada controlada antes de iniciar a fila de teste.")
                for task in pending:
                    self.base.require_lead(user, task["lead_id"])
                    self.validate_lead(task["lead_id"], self.user(task["owner_id"]), dict(task))
                    if campaign["is_test"] and task["phone"] not in test_phones(self.env):
                        raise ValueError("Telefone fora da lista de testes.")
            status = "active" if operation == "start" else "paused"
            self.db.execute("UPDATE voice_campaigns SET status=? WHERE id=?", (status, cid))
            self.audit("campaign_" + operation, user["id"], detail={"campaign_id": cid})
        return {"ok": True, "status": status}

    def complete_campaigns(self):
        self.db.execute("""UPDATE voice_campaigns SET status='completed' WHERE status='active'
            AND NOT EXISTS (SELECT 1 FROM voice_tasks t WHERE t.campaign_id=voice_campaigns.id
                AND t.status IN ('queued','leased','running','paused'))
            AND NOT EXISTS (SELECT 1 FROM voice_calls c JOIN voice_tasks t ON t.id=c.task_id
                WHERE t.campaign_id=voice_campaigns.id AND c.active=1)""")

    def call(self, cid):
        row = self.db.execute("SELECT * FROM voice_calls WHERE id=?", (cid,)).fetchone()
        return dict(row) if row else None

    def frequency_ok(self, number, policy, at):
        daily = self.db.execute("SELECT count(*) FROM voice_calls WHERE phone=? AND counted=1 AND created>=?",
                                (number, iso(day_start(at)))).fetchone()[0]
        weekly = self.db.execute("SELECT count(*) FROM voice_calls WHERE phone=? AND counted=1 AND created>?",
                                 (number, iso(at - timedelta(days=7)))).fetchone()[0]
        return daily < policy.daily_attempts and weekly < policy.weekly_attempts

    def claim(self, worker, at=None):
        from .tools import DISABLED_VOICE_TIME_TOOLS, VOICE_TIME_DISABLED_REASON
        at = at or instant()
        ready = self.readiness()
        if ready["missing"]:
            return None
        with self.atomic():
            if self.db.execute("SELECT 1 FROM voice_calls WHERE active=1").fetchone():
                return None
            self.db.execute("UPDATE voice_tasks SET status='queued',lease_owner=NULL,lease_until=NULL WHERE status='leased' AND lease_until<?", (iso(at),))
            control = self.control()
            rows = self.db.execute("""SELECT t.*,c.is_test,c.version_id,c.policy FROM voice_tasks t
                JOIN voice_campaigns c ON c.id=t.campaign_id WHERE t.status='queued' AND t.due<=?
                AND c.status='active' AND (c.is_test=1 OR ?=1)
                ORDER BY t.priority DESC, CASE WHEN t.owner_id=? THEN 1 ELSE 0 END,t.due,t.created LIMIT 100""",
                (iso(at), int(bool(control["enabled"] and ready["test_verified"])), control["last_owner"])).fetchall()
            for row in rows:
                task = dict(row)
                if task["priority"] and "request_callback" in DISABLED_VOICE_TIME_TOOLS:
                    self.db.execute("UPDATE voice_tasks SET status='review',reason=?,lease_owner=NULL,lease_until=NULL WHERE id=?", (VOICE_TIME_DISABLED_REASON, task["id"]))
                    continue
                # Existing selections cannot silently acquire a new script/policy.
                if task["version_id"] != control["version_id"] or task["policy"] != encode(self.policy().model_dump()):
                    self.db.execute("UPDATE voice_tasks SET status='review',reason='Roteiro ou política mudou. Revise uma nova seleção.' WHERE id=?", (task["id"],))
                    continue
                policy = Policy.model_validate_json(task["policy"])
                try:
                    self.validate_lead(task["lead_id"], self.user(task["owner_id"]), task)
                    if task["is_test"] and task["phone"] not in test_phones(self.env):
                        raise ValueError("Telefone fora da lista de testes.")
                except (ValueError, AccessError) as exc:
                    self.db.execute("UPDATE voice_tasks SET status='cancelled',reason=? WHERE id=?", (str(exc), task["id"]))
                    continue
                if not permitted(at, policy):
                    self.db.execute("UPDATE voice_tasks SET due=?,reason='Aguardando janela permitida.' WHERE id=?", (iso(next_window(at, policy)), task["id"]))
                    continue
                if not self.frequency_ok(task["phone"], policy, at):
                    self.db.execute("UPDATE voice_tasks SET status='review',reason='Limite de tentativas atingido; decisão humana necessária.' WHERE id=?", (task["id"],))
                    continue
                count, reserved = self.db.execute("SELECT count(*),coalesce(sum(reserve_cents),0) FROM voice_calls WHERE counted=1 AND created>=?", (iso(day_start(at)),)).fetchone()
                if count >= policy.daily_calls or reserved + policy.reserve_per_call_cents > policy.daily_budget_cents:
                    if task["priority"]:
                        self.db.execute("UPDATE voice_tasks SET status='review',reason='Retorno combinado sem orçamento ou limite disponível; revisão necessária.' WHERE id=?", (task["id"],))
                    else:
                        self.db.execute("UPDATE voice_tasks SET due=?,reason='Limite diário; aguardando próximo dia permitido.' WHERE id=?", (iso(next_window(day_start(at) + timedelta(days=1), policy)), task["id"]))
                    continue
                # A promised callback missed by more than 15 min is never silently shifted.
                if task["priority"] and at - parse(task["due"]) > timedelta(minutes=15):
                    self.db.execute("UPDATE voice_tasks SET status='review',reason='Horário combinado passou. Combine novo retorno.' WHERE id=?", (task["id"],))
                    continue
                self.db.execute("UPDATE voice_tasks SET status='leased',lease_owner=?,lease_until=? WHERE id=?",
                                (worker, iso(at + timedelta(seconds=30)), task["id"]))
                return task["id"]
            self.complete_campaigns()
        return None

    def begin_call(self, tid, worker, at=None):
        from .tools import DISABLED_VOICE_TIME_TOOLS, VOICE_TIME_DISABLED_REASON
        at = at or instant()
        with self.atomic():
            task = self.db.execute("""SELECT t.*,c.is_test,c.version_id,c.policy,c.status campaign_status FROM voice_tasks t
                JOIN voice_campaigns c ON c.id=t.campaign_id WHERE t.id=? AND t.status='leased'
                AND t.lease_owner=? AND t.lease_until>?""", (tid, worker, iso(at))).fetchone()
            if not task or task["campaign_status"] != "active":
                return None
            if task["priority"] and "request_callback" in DISABLED_VOICE_TIME_TOOLS:
                self.db.execute("UPDATE voice_tasks SET status='review',reason=?,lease_owner=NULL,lease_until=NULL WHERE id=?", (VOICE_TIME_DISABLED_REASON, tid))
                return None
            ready = self.readiness()
            if ready["missing"] or (not task["is_test"] and ready["state"] != "active"):
                return None
            if task["version_id"] != self.control()["version_id"] or task["policy"] != encode(self.policy().model_dump()):
                return None
            policy = Policy.model_validate_json(task["policy"])
            self.validate_lead(task["lead_id"], self.user(task["owner_id"]), dict(task))
            if not permitted(at, policy) or not self.frequency_ok(task["phone"], policy, at):
                return None
            if self.db.execute("SELECT 1 FROM voice_calls WHERE active=1").fetchone():
                return None
            count, reserved = self.db.execute("SELECT count(*),coalesce(sum(reserve_cents),0) FROM voice_calls WHERE counted=1 AND created>=?", (iso(day_start(at)),)).fetchone()
            if count >= policy.daily_calls or reserved + policy.reserve_per_call_cents > policy.daily_budget_cents:
                return None
            cfg, cid = settings(self.env), uid()
            self.db.execute("""INSERT INTO voice_calls(id,task_id,lead_id,owner_id,phone,from_number,
                version_id,policy,model,voice,created,reserve_cents,currency,is_test,test_fingerprint,transcription_model)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (cid, tid, task["lead_id"], task["owner_id"], task["phone"], cfg["from_number"],
                 task["version_id"], task["policy"], cfg["model"], cfg["voice"], iso(at),
                 policy.reserve_per_call_cents, policy.currency, task["is_test"], self.fingerprint(), cfg["transcription_model"]))
            self.db.execute("UPDATE voice_tasks SET status='running',lease_owner=NULL,lease_until=NULL WHERE id=?", (tid,))
            self.db.execute("UPDATE voice_control SET last_owner=? WHERE id=1", (task["owner_id"],))
            self.audit("dial_requested", task["owner_id"], cid)
            return self.call(cid)

    def bind_sid(self, cid, sid):
        with self.db:
            row = self.call(cid)
            if row["provider_sid"] and row["provider_sid"] != sid:
                raise ValueError("Identificador do provedor conflitante.")
            self.db.execute("UPDATE voice_calls SET provider_sid=?,status=CASE WHEN status IN ('creating','unknown') THEN 'queued' ELSE status END WHERE id=?", (sid, cid))

    def failed_create(self, cid, category):
        with self.atomic():
            call = self.call(cid)
            if call["provider_sid"] or call["status"] in TERMINAL:
                return
            if category == "unknown":
                self.db.execute("UPDATE voice_calls SET status='unknown',end_reason='Criação incerta; reconciliação obrigatória.',next_action='human_review' WHERE id=?", (cid,))
                return
            self.db.execute("UPDATE voice_calls SET status='failed',active=0,counted=0,reserve_cents=0,ended=?,end_reason=? WHERE id=?", (iso(), category, cid))
            if category == "transient":
                task = self.db.execute("SELECT failures FROM voice_tasks WHERE id=?", (call["task_id"],)).fetchone()
                failures = task[0] + 1
                self.db.execute("UPDATE voice_tasks SET failures=?,status=?,due=?,reason='Solicitação recusada antes da criação; espera progressiva.' WHERE id=?",
                                (failures, "queued" if failures <= 3 else "review", iso(instant() + timedelta(seconds=30 * 2 ** failures)), call["task_id"]))
            else:
                self.db.execute("UPDATE voice_tasks SET status='review',reason=? WHERE id=?", ("Confira configuração ou número antes de tentar.", call["task_id"]))
            if category == "configuration":
                self.db.execute("UPDATE voice_control SET enabled=0,fault='Falha de autenticação ou configuração. Corrija no servidor e refaça o teste.' WHERE id=1")
            if category == "invalid_number":
                self.db.execute("INSERT OR IGNORE INTO voice_suspensions VALUES (?,?,?)",
                                (call["phone"], "Número inválido confirmado pela Twilio.", iso()))

    def apply_event(self, cid, key, status, payload, seq=None, at=None):
        at = at or instant()
        if status not in STATES and status not in TERMINAL:
            raise ValueError("Estado do provedor inválido.")
        with self.atomic():
            call = self.call(cid)
            if not call:
                raise ValueError("Ligação não registrada.")
            inserted = self.db.execute("INSERT OR IGNORE INTO voice_events VALUES (?,?,?,?,?)",
                (cid, key, status, encode(payload), iso(at))).rowcount
            if not inserted or call["status"] in TERMINAL:
                return False
            if seq is not None and seq <= call["seq"]:
                return False
            if status not in TERMINAL and STATES.get(status, -1) < STATES.get(call["status"], -1):
                return False
            duration = max(0, min(int(payload.get("duration") or 0), 86400))
            self.db.execute("""UPDATE voice_calls SET status=?,seq=?,duration=max(duration,?),
                provider_price=coalesce(?,provider_price),provider_currency=coalesce(?,provider_currency) WHERE id=?""",
                (status, seq if seq is not None else call["seq"], duration, payload.get("price"), payload.get("price_unit"), cid))
            if status in TERMINAL:
                if payload.get("error_code") == "21211":
                    self.db.execute("INSERT OR IGNORE INTO voice_suspensions VALUES (?,?,?)",
                                    (call["phone"], "Número inválido confirmado pela Twilio.", iso(at)))
                self.db.execute("UPDATE voice_calls SET active=0,ended=? WHERE id=?", (iso(at), cid))
                self.finish_task(self.call(cid), at)
            return True

    def finish_task(self, call, at):
        task = self.db.execute("SELECT t.*,c.status campaign_status FROM voice_tasks t JOIN voice_campaigns c ON c.id=t.campaign_id WHERE t.id=?", (call["task_id"],)).fetchone()
        policy = Policy.model_validate_json(call["policy"])
        action, status, due, priority, reason = call["next_action"], "done", iso(at), 0, ""
        if action == "callback" and call["callback_at"]:
            if permitted(parse(call["callback_at"]), policy) and parse(call["callback_at"]) > at:
                status, due, priority = "queued", call["callback_at"], 1
            else:
                status, reason = "review", "Retorno solicitado fora da janela ou no passado."
        elif action in ("do_not_contact", "no_interest"):
            status, reason = "done", "Sequência encerrada conforme pedido."
        elif action == "human_review":
            status, reason = "review", call["end_reason"] or "Revisão solicitada."
        elif call["status"] in ("no-answer", "busy") or call["answered_by"].startswith("machine"):
            status, due = "queued", iso(retry_at(at, call["status"], policy))
        elif call["status"] in ("failed", "canceled") or not call["human_confirmed"]:
            status, reason = "review", "Resultado técnico sem conversa humana confirmada. Confira antes de nova tentativa."
        if task["campaign_status"] == "cancelled" and status == "queued":
            status, reason = "cancelled", "Lote cancelado; nenhum retorno será disparado."
        if call["is_test"] and status == "queued":
            status, reason = "review", "Teste encerrado; nova chamada exige nova confirmação."
        if status == "queued" and not self.frequency_ok(call["phone"], policy, at):
            status, reason = "review", "Limite atingido; decisão humana necessária."
        if status == "queued":
            try:
                self.validate_lead(call["lead_id"], self.user(call["owner_id"]), call)
            except (ValueError, AccessError):
                status, reason = "cancelled", "Contato deixou de ser elegível."
        self.db.execute("UPDATE voice_tasks SET status=?,due=?,priority=?,reason=? WHERE id=?", (status, due, priority, reason, call["task_id"]))
        self.complete_campaigns()
        if not call["summary"]:
            self.db.execute("UPDATE voice_calls SET summary='Sem resumo estruturado. Confira o resultado técnico e as evidências; não inferir desinteresse.',classification='human_review' WHERE id=?", (call["id"],))

    def block(self, cid, reason="Pedido de não contato"):
        call = self.call(cid)
        with self.atomic():
            self.db.execute("INSERT OR IGNORE INTO voice_blocks VALUES (?,?,?,?)", (call["phone"], reason, cid, iso()))
            self.db.execute("UPDATE voice_tasks SET status='cancelled',reason='Telefone bloqueado em todas as carteiras.' WHERE phone=? AND status IN ('queued','leased','paused')", (call["phone"],))
            self.db.execute("UPDATE voice_calls SET next_action='do_not_contact' WHERE id=?", (cid,))
            for row in self.db.execute("SELECT id,contact FROM leads").fetchall():
                try:
                    matches = phone(row["contact"]) == call["phone"]
                except ValueError:
                    matches = False
                if matches:
                    self.db.execute("UPDATE leads SET blocked=1,followup='',updated=? WHERE id=?", (stamp(), row["id"]))
                    self.db.execute("UPDATE cadence_runs SET status='cancelled' WHERE lead_id=? AND status='active'", (row["id"],))
                    self.db.execute("UPDATE gf_mail SET status='cancelled' WHERE lead_id=? AND status IN ('draft','failed')", (row["id"],))
            self.audit("phone_blocked", call["owner_id"], cid)

    def transcript(self, cid, item, role, text, interrupted=False):
        if role not in ("user", "assistant") or not item or len(item) > 200 or len(text) > 16000:
            raise ValueError("Transcrição inválida.")
        with self.db:
            self.db.execute("""INSERT INTO voice_transcripts VALUES (?,?,?,?,?,?)
                ON CONFLICT(call_id,item_id) DO UPDATE SET text=excluded.text,interrupted=max(interrupted,excluded.interrupted)""",
                (cid, item, role, text, int(interrupted), iso()))

    def verify_test(self, user, cid, confirmed):
        user = self.user(user, "manager")
        call = self.scoped_call(user, cid)
        if confirmed is not True or not call["is_test"] or call["status"] != "completed" or not call["stream_ended"] or min(call["input_bytes"], call["output_bytes"]) <= 0:
            raise ValueError("Teste precisa encerrar com áudio nos dois sentidos; confira a persistência e confirme os efeitos.")
        if call["test_fingerprint"] != self.fingerprint():
            raise ValueError("Configuração alterada desde o teste. Realize outro teste controlado.")
        with self.atomic():
            self.db.execute("UPDATE voice_calls SET test_verified=1 WHERE id=?", (cid,))
            self.db.execute("UPDATE voice_control SET test_call=?,enabled=0 WHERE id=1", (cid,))
            self.audit("test_verified_by_operator", user["id"], cid)
        return {"ok": True}

    def manual_attempt(self, user, lid, when, key, note):
        """A reported outside call counts toward frequency, without claiming provider evidence."""
        import re
        user = self.user(user)
        at = parse(when)
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
            raise ValueError("Identificador inválido. Abra novamente o formulário.")
        if not instant() - timedelta(days=7) <= at <= instant():
            raise ValueError("Registre somente chamadas realizadas nos últimos sete dias.")
        if not isinstance(note, str) or not 5 <= len(note.strip()) <= 1000:
            raise ValueError("Descreva o registro manual em até 1.000 caracteres.")
        self.base.require_lead(user, lid)
        lead = self.base.lead(lid)
        number = phone(lead["contact"])
        assignment = self.db.execute("SELECT user_id FROM team_assignments WHERE lead_id=?", (lid,)).fetchone()
        version = self.version()
        if not assignment or not version:
            raise ValueError("Defina responsável e versão do agente antes de registrar a tentativa.")
        p, cfg = self.policy(), settings(self.env)
        with self.atomic():
            old = self.call(key)
            if old:
                if old["lead_id"] != lid or old["status"] != "manual_reported":
                    raise ValueError("Registro manual conflitante.")
                return {"ok": True, "id": key}
            self.db.execute("INSERT INTO voice_campaigns VALUES (?,?,?,?,?,?,?,?)",
                            (key, user["id"], "Registro manual externo", "done", encode(p.model_dump()), version["id"], 0, iso(at)))
            self.db.execute("""INSERT INTO voice_tasks(id,campaign_id,lead_id,owner_id,phone,status,due,created)
                VALUES (?,?,?,?,?,'done',?,?)""", (key, key, lid, assignment[0], number, iso(at), iso(at)))
            self.db.execute("""INSERT INTO voice_calls(id,task_id,lead_id,owner_id,phone,from_number,version_id,policy,
                model,voice,status,active,created,ended,summary,end_reason,reserve_cents,currency,next_action)
                VALUES (?,?,?,?,?,?,?,?,?,?,'manual_reported',0,?,?,?,?,?,?,'human_review')""",
                (key, key, lid, assignment[0], number, "", version["id"], encode(p.model_dump()), "", "",
                 iso(at), iso(at), note.strip(), "Registro declarado pelo operador, sem resultado técnico do provedor.",
                 p.reserve_per_call_cents, p.currency))
            self.audit("manual_attempt_recorded", user["id"], key)
        return {"ok": True, "id": key}

    def review(self, user, cid, classification, stage, reason):
        from .tools import CLASSIFICATIONS
        user = self.user(user, "move")
        call = self.scoped_call(user, cid)
        if classification not in CLASSIFICATIONS or not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
            raise ValueError("Informe classificação e justificativa da revisão.")
        if stage not in ("", "new", "contacted", "qualified", "meeting", "proposal", "lost"):
            raise ValueError("Etapa inválida. Ganho permanece na confirmação manual do funil.")
        if call["is_test"]:
            raise ValueError("Teste não participa das decisões comerciais.")
        # Existing pipeline method owns its short transaction, no external request.
        if stage:
            self.base.move(user, call["lead_id"], stage, reason.strip()[:1000] if stage == "lost" else None)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO voice_decisions VALUES (?,?,?,?,?,?)",
                            (cid, user["id"], classification, stage, reason.strip(), iso()))
            self.audit("commercial_reviewed", user["id"], cid, {"classification": classification, "stage": stage})
        return {"ok": True}

    def visible(self, user):
        user = self.user(user)
        return user, self.base.visible_ids(user)

    def listing(self, user, start=None, end=None, owner=None, campaign=None):
        user, visible = self.visible(user)
        lower = parse(start) if start else instant() - timedelta(days=30)
        upper = parse(end) if end else instant() + timedelta(seconds=1)
        if not timedelta(0) < upper - lower <= timedelta(days=366):
            raise ValueError("Informe um período de até 366 dias.")
        where, args = "c.created>=? AND c.created<?", [iso(lower), iso(upper)]
        if owner:
            where += " AND c.owner_id=?"
            args.append(int(owner))
        if campaign:
            where += " AND t.campaign_id=?"
            args.append(campaign)
        rows = self.db.execute("""SELECT c.*,t.campaign_id FROM voice_calls c JOIN voice_tasks t ON t.id=c.task_id
            WHERE """ + where + " ORDER BY c.created DESC LIMIT 5000", args).fetchall()  # noqa: S608
        calls = [dict(r) for r in rows if r["lead_id"] in visible]
        for call in calls:
            for key in ("policy", "test_fingerprint", "stream_sid", "provider_sid"):
                call.pop(key, None)
        tasks = [dict(r) for r in self.db.execute("SELECT * FROM voice_tasks ORDER BY priority DESC,due LIMIT 5000")
                 if r["lead_id"] in visible and (not owner or r["owner_id"] == int(owner)) and (not campaign or r["campaign_id"] == campaign)]
        campaign_ids = {t["campaign_id"] for t in tasks} | {c["campaign_id"] for c in calls}
        campaigns = [{**dict(r), "can_control": user["role"] == "manager" or r["actor_id"] == user["id"]} for r in self.db.execute("SELECT id,actor_id,name,status,is_test,created FROM voice_campaigns ORDER BY created DESC")
                     if r["id"] in campaign_ids]
        for item in campaigns:
            batch_tasks = [t for t in tasks if t["campaign_id"] == item["id"]]
            batch_calls = [c for c in calls if c["campaign_id"] == item["id"]]
            item["queue_counts"] = {status: sum(t["status"] == status for t in batch_tasks)
                                    for status in ("queued", "leased", "running", "paused", "review", "done", "cancelled")}
            item["attempts"] = sum(bool(c["counted"]) for c in batch_calls)
            item["human_confirmed"] = sum(bool(c["human_confirmed"]) for c in batch_calls)
            item["is_test"] = bool(item["is_test"])
        real = [c for c in calls if not c["is_test"] and c["counted"]]
        decisions = {r["call_id"]: dict(r) for r in self.db.execute("SELECT * FROM voice_decisions") if r["call_id"] in {c["id"] for c in calls}}
        real_ids = {c["id"] for c in real}
        meetings = self.db.execute("""SELECT DISTINCT a.meeting_id,a.call_id FROM voice_calendar_actions a
            JOIN gf_calendar g ON g.meeting_id=a.meeting_id WHERE g.status='synced' AND g.operation='upsert'
            AND a.kind IN ('book','reschedule')""").fetchall()
        sales = self.base.management(lower.astimezone(ZONE).date().isoformat(), upper.astimezone(ZONE).date().isoformat())["rows"]
        metrics = {"attempted": len(real), "provider_answered": sum(c["status"] in ("in-progress", "completed") for c in real),
                   "human_confirmed": sum(bool(c["human_confirmed"]) for c in real), "useful": sum(bool(c["useful"]) for c in real),
                   "suggested_qualified": sum(c["classification"] == "qualified" for c in real),
                   "approved_qualified": sum(d["classification"] == "qualified" for k, d in decisions.items() if k in real_ids),
                   "meetings_created": len({r["meeting_id"] for r in meetings if r["call_id"] in real_ids}),
                   "confirmed_sales_period": sum(r["wins"] for r in sales if (user["role"] == "manager" or r["user"]["id"] == user["id"]) and (not owner or r["user"]["id"] == int(owner)))}
        result = {"readiness": self.readiness(), "tasks": tasks, "calls": calls[:500], "campaigns": campaigns, "decisions": decisions,
                  "metrics": metrics, "truncated": len(calls) >= 5000, "start": iso(lower), "end": iso(upper)}
        occupied = self.db.execute("SELECT count(*) FROM voice_calls WHERE active=1").fetchone()[0]
        result["diagnostics"] = {"mode": "progressive", "capacity": 1, "occupied": occupied,
            "available": max(0, 1 - occupied), "external_connectivity": "not_validated",
            "public_ingress": "requires_https_wss", "voice_calendar_actions": "disabled",
            "voice_callbacks": "disabled", "recording": False}
        if user["role"] == "manager":
            result["version"] = self.version()
            result["test_phones"] = sorted(test_phones(self.env))
        else:
            result["readiness"].pop("missing", None)
            result["readiness"].pop("model", None)
            result["readiness"].pop("voice", None)
        return result

    def detail(self, user, cid):
        call = self.scoped_call(user, cid)
        return {"call": call, "transcripts": [dict(r) for r in self.db.execute("SELECT * FROM voice_transcripts WHERE call_id=? ORDER BY created,item_id", (cid,))],
                "evidence": [dict(r) for r in self.db.execute("SELECT * FROM voice_evidence WHERE call_id=?", (cid,))],
                "tools": [dict(r) for r in self.db.execute("SELECT name,status,result,created FROM voice_tools WHERE call_id=? ORDER BY created", (cid,))],
                "version": self.version(call["version_id"]), "decision": dict(r) if (r := self.db.execute("SELECT * FROM voice_decisions WHERE call_id=?", (cid,)).fetchone()) else None}

    def cleanup(self, at=None):
        at = at or instant()
        cutoff = iso(at - timedelta(days=self.policy().retention_days))
        with self.atomic():
            ids = [r[0] for r in self.db.execute("SELECT id FROM voice_calls WHERE active=0 AND retained=1 AND created<?", (cutoff,))]
            for cid in ids:
                for table in ("voice_transcripts", "voice_evidence", "voice_tools", "voice_offers"):
                    self.db.execute("DELETE FROM " + table + " WHERE call_id=?", (cid,))  # noqa: S608
                self.db.execute("UPDATE voice_calendar_actions SET payload='{}',result='{}' WHERE call_id=?", (cid,))
                self.db.execute("UPDATE voice_decisions SET reason='Conteúdo removido pela política de retenção.' WHERE call_id=?", (cid,))
                self.db.execute("UPDATE voice_calls SET summary='',rationale='',retained=0 WHERE id=?", (cid,))
            self.db.execute("DELETE FROM voice_previews WHERE expires<?", (cutoff,))
        return len(ids)
