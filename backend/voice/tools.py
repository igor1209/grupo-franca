"""Explicit model capabilities. Identity and authorization come only from the stored call."""
from datetime import datetime, timedelta
import json
import re
from typing import Literal

from pydantic import Field, ValidationError
from .. import google_accounts, whatsapp
from ..core import stamp
from ..team import AccessError
from .policy import Strict, Policy, ZONE, compact, instant, iso, parse, permitted
from .store import digest, encode, uid

CLASSIFICATIONS = {"qualified", "evaluating", "no_interest", "out_of_profile", "human_review"}
FIELDS = Literal["company", "activity", "difficulty", "process", "interest", "decision_role", "timing", "next_action"]


class Empty(Strict):
    pass


class Evidence(Strict):
    field: FIELDS
    certainty: Literal["confirmed", "inference", "missing"]
    value: str = Field(max_length=1000)
    item_id: str = Field(max_length=200)
    quote: str = Field(max_length=2000)


class Confirmation(Strict):
    item_id: str = Field(min_length=1, max_length=200)
    quote: str = Field(min_length=1, max_length=2000)


class Booking(Confirmation):
    offer_id: str = Field(min_length=1, max_length=100)
    start: str = Field(min_length=1, max_length=64)


class MeetingOffer(Strict):
    meeting_id: int = Field(gt=0)
    operation: Literal["reschedule", "cancel"]


class ChangeMeeting(Booking):
    meeting_id: int = Field(gt=0)


class CancelMeeting(Confirmation):
    meeting_id: int = Field(gt=0)
    offer_id: str = Field(min_length=1, max_length=100)


class Callback(Confirmation):
    at: str = Field(min_length=1, max_length=64)
    offer_id: str = Field(min_length=1, max_length=100)


class PrepareCallback(Strict):
    at: str = Field(min_length=1, max_length=64)


class Review(Strict):
    reason: str = Field(min_length=5, max_length=1000)


class Result(Strict):
    classification: Literal["qualified", "evaluating", "no_interest", "out_of_profile", "human_review"]
    summary: str = Field(min_length=5, max_length=4000)
    next_action: Literal["none", "seller_review", "no_interest"]


class WhatsAppSuggestion(Confirmation):
    category: Literal["confirmation", "scheduling", "qualification", "return"]


class Ending(Strict):
    reason: Literal["finished", "human_requested", "wrong_person", "poor_audio", "no_interest"]


MODELS = {
    "lead_context": (Empty, "Consultar somente os dados mínimos do interlocutor atual e as reuniões dele."),
    "record_evidence": (Evidence, "Registrar informação confirmada, inferência ou lacuna; cite a fala e seu item_id. Interesse: advance/unsure/no. Decisão: decision_maker/confirmed_path/unknown."),
    "available_slots": (Empty, "Consultar horários atuais da agenda do responsável e receber uma oferta com vencimento."),
    "book_meeting": (Booking, "Reservar um horário de uma oferta após nova concordância explícita do interlocutor."),
    "prepare_meeting_change": (MeetingOffer, "Identificar reunião e preparar oferta de reagendamento ou cancelamento para confirmação."),
    "reschedule_meeting": (ChangeMeeting, "Reagendar a reunião identificada após confirmar data e hora com o interlocutor."),
    "cancel_meeting": (CancelMeeting, "Cancelar somente a reunião identificada após nova confirmação do interlocutor."),
    "request_callback": (Callback, "Registrar data e hora explicitamente combinadas, com offset de Brasília."),
    "prepare_callback": (PrepareCallback, "Validar a data e hora do retorno antes de pedir uma nova confirmação explícita."),
    "do_not_contact": (Confirmation, "Bloquear imediatamente o telefone em todas as carteiras mediante pedido de não contato."),
    "human_review": (Review, "Encaminhar dúvida, áudio ruim, pedido de humano ou contradição ao vendedor."),
    "record_result": (Result, "Registrar resumo e sugestão comercial sujeita aos critérios e à revisão humana."),
    "whatsapp_suggestion": (WhatsAppSuggestion, "Registrar autorização e preparar sugestão com modelo existente; nunca enviar."),
    "end_conversation": (Ending, "Encerrar após a despedida; não transferir nem iniciar nova chamada."),
}


DISABLED_VOICE_TIME_TOOLS = frozenset({
    "book_meeting", "prepare_meeting_change", "reschedule_meeting", "cancel_meeting",
    "prepare_callback", "request_callback",
})
VOICE_TIME_DISABLED_REASON = (
    "Ações de agenda e retorno por voz desativadas: validação entre fala, horário confirmado "
    "e reserva ainda pendente. Não confirme agendamento nem retorno; encaminhe ao vendedor."
)


def schemas():
    result = []
    for name, (model, description) in MODELS.items():
        if name in DISABLED_VOICE_TIME_TOOLS:
            continue
        schema = model.model_json_schema()
        schema.pop("title", None)
        result.append({"type": "function", "name": name, "description": description, "parameters": schema})
    return result


def evidence_quote(repo, cid, item_id, quote, after=None):
    row = repo.db.execute("SELECT * FROM voice_transcripts WHERE call_id=? AND item_id=? AND role='user'", (cid, item_id)).fetchone()
    if not row or not quote.strip() or compact(quote) not in compact(row["text"]):
        raise ValueError("A evidência precisa ser uma citação literal da transcrição atual, com item_id válido.")
    if after and row["created"] <= after:
        raise ValueError("Aguarde uma nova confirmação depois de apresentar esta ação.")
    return row


def affirmative(text):
    value = compact(text).strip(" .,!?")
    if re.search(r"\b(nao|talvez|depois|ainda|mas|porem)\b", value):
        return False
    return bool(re.search(r"\b(sim|confirmo|confirmado|concordo|pode agendar|pode marcar|pode cancelar|pode reagendar|pode ser|combinado|esta certo|quero)\b", value))


def classification(repo, cid, requested):
    rows = {r["field"]: dict(r) for r in repo.db.execute("SELECT * FROM voice_evidence WHERE call_id=?", (cid,))}
    facts = {k: v for k, v in rows.items() if v["certainty"] == "confirmed" and v["quote"]}
    version = repo.version(repo.call(cid)["version_id"])["content"]
    need = compact(facts.get("difficulty", {}).get("quote", ""))
    fit = any(compact(word) in need for word in version["fit_terms"])
    interest = facts.get("interest", {})
    decision = facts.get("decision_role", {})
    explicit_interest = interest.get("value") == "advance" and affirmative(interest.get("quote", ""))
    explicit_decision = decision.get("value") in ("decision_maker", "confirmed_path") and bool(re.search(
        r"\b(socio|dono|proprietari[oa]|decido|responsavel|diretor|diretora|gerente|apresento|coloco.*contato)\b", compact(decision.get("quote", ""))))
    if requested == "qualified":
        if fit and explicit_interest and explicit_decision:
            return "qualified", "Necessidade compatível, interesse explícito e decisão/caminho confirmados com citações."
        return "human_review", "Faltam evidências confirmadas de compatibilidade, interesse em avançar ou caminho decisório."
    if requested == "out_of_profile":
        all_quotes = compact(" ".join(v["quote"] for v in facts.values()))
        if any(compact(term) in all_quotes for term in version["exclusion_terms"]):
            return requested, "Citação corresponde a critério de exclusão aprovado; revisar interpretação."
        return "human_review", "Sem evidência concreta de incompatibilidade com critério aprovado."
    if requested == "no_interest":
        if interest.get("value") == "no" and re.search(r"\b(nao.*interess\w*|sem interesse|nao quero|nao preciso)\b", compact(interest.get("quote", ""))):
            return requested, "Recusa explícita da proposta atual. Não equivale a bloqueio permanente."
        return "human_review", "Recusa explícita não comprovada."
    if requested == "evaluating" and not (facts.get("difficulty") or interest):
        return "human_review", "Informação insuficiente."
    return requested, "Sugestão pendente de revisão humana; confira confirmações, inferências e lacunas."


class AgentTools:
    def __init__(self, repo, cid):
        self.repo, self.cid = repo, cid

    def run(self, name, arguments, tool_id):
        repo, cid = self.repo, self.cid
        claimed = False
        try:
            if name not in MODELS or not isinstance(tool_id, str) or not 1 <= len(tool_id) <= 200:
                raise ValueError("Ferramenta não permitida.")
            if not isinstance(arguments, dict) or len(encode(arguments)) > 16000:
                raise ValueError("Argumentos inválidos.")
            args = MODELS[name][0].model_validate(arguments)
            # A safety stop is permitted even after consent was withdrawn, but not after reassignment.
            call, user, lead = repo.actor_for_call(cid, allow_blocked=name in ("do_not_contact", "end_conversation", "human_review"))
            # Check before cached results: an old successful tool ID cannot re-enable an action.
            if name in DISABLED_VOICE_TIME_TOOLS:
                with repo.db:
                    repo.db.execute("UPDATE voice_calls SET next_action='human_review' WHERE id=?", (cid,))
                    repo.audit("voice_time_action_disabled", user["id"], cid, {"tool": name})
                raise ValueError(VOICE_TIME_DISABLED_REASON)
            with repo.atomic():
                previous = repo.db.execute("SELECT * FROM voice_tools WHERE call_id=? AND tool_id=?", (cid, tool_id)).fetchone()
                if previous:
                    if previous["name"] != name or previous["args_hash"] != digest(arguments):
                        raise ValueError("Identificador de ferramenta reutilizado com argumentos diferentes.")
                    if previous["status"] == "done":
                        return json.loads(previous["result"])
                    return {"ok": False, "error": "Ação já iniciada. Confira o resultado antes de repetir.", "review": True}
                count = repo.db.execute("SELECT count(*) FROM voice_tools WHERE call_id=?", (cid,)).fetchone()[0]
                if count >= 40:
                    raise ValueError("Limite de ferramentas desta ligação. Encaminhe para revisão humana.")
                repo.db.execute("INSERT INTO voice_tools(call_id,tool_id,name,args_hash,status,created) VALUES (?,?,?,?,?,?)",
                                (cid, tool_id, name, digest(arguments), "running", iso()))
                claimed = True
            result = self.execute(name, args, call, user, lead)
        except ValidationError:
            result = {"ok": False, "error": "Argumentos não correspondem ao schema. Não confirme a ação."}
        except (ValueError, AccessError) as exc:
            result = {"ok": False, "error": str(exc), "review": True}
        except Exception:
            result = {"ok": False, "error": "Serviço indisponível. Ação não confirmada; encaminhe ao vendedor.", "review": True}
        if claimed:
            with repo.db:
                repo.db.execute("UPDATE voice_tools SET status='done',result=? WHERE call_id=? AND tool_id=?",
                                (encode(result), cid, tool_id))
        return result

    def offer(self, kind, payload):
        key = uid()
        with self.repo.db:
            self.repo.db.execute("INSERT INTO voice_offers VALUES (?,?,?,?,?,?)",
                (key, self.cid, kind, encode(payload), iso(), iso(instant() + timedelta(minutes=3))))
        return {"offer_id": key, **payload, "timezone": "America/Sao_Paulo", "expires_in_seconds": 180}

    def consent(self, args, kind):
        row = self.repo.db.execute("SELECT * FROM voice_offers WHERE id=? AND call_id=? AND kind=?",
                                  (args.offer_id, self.cid, kind)).fetchone()
        if not row or row["expires"] <= iso():
            raise ValueError("Oferta ausente ou expirada. Consulte novamente e peça nova confirmação.")
        transcript = evidence_quote(self.repo, self.cid, args.item_id, args.quote, after=row["created"])
        if not affirmative(transcript["text"]):
            raise ValueError("Confirmação ambígua. Peça concordância explícita com a ação, data e hora.")
        # Require a completed, audible assistant confirmation question after the offer.
        prompt = self.repo.db.execute("""SELECT text FROM voice_transcripts WHERE call_id=? AND role='assistant'
            AND interrupted=0 AND created>? AND created<(SELECT created FROM voice_transcripts WHERE call_id=? AND item_id=?)
            ORDER BY created DESC LIMIT 1""", (self.cid, row["created"], self.cid, args.item_id)).fetchone()
        if not prompt or not re.search(r"(confirm|pode|combin|agend|cancel|reagend)", compact(prompt[0])):
            raise ValueError("Apresente a ação ao interlocutor e aguarde a confirmação antes de executá-la.")
        return json.loads(row["payload"])

    def bind_calendar(self, call, user):
        self.repo.user(user, "book")
        if call["is_test"]:
            raise ValueError("Modo de teste: nenhum evento ou convite real será criado. Encaminhe para revisão.")
        base = self.repo.base
        google_accounts.bind(base, user)
        if not base.credentials.ready("google") or not base.credentials.checked.get("google"):
            raise ValueError("Agenda não autorizada e verificada. Registre pendência para o vendedor.")
        google_accounts.guard_lead_calendar(base, call["lead_id"])
        return base

    def meeting(self, mid, call):
        row = self.repo.db.execute("SELECT * FROM meetings WHERE id=? AND lead_id=? AND active=1", (mid, call["lead_id"])).fetchone()
        if not row:
            raise ValueError("Reunião ativa não encontrada neste contato.")
        return dict(row)

    def calendar_action(self, kind, args, call, user):
        repo, cid = self.repo, self.cid
        if kind + "_meeting" in DISABLED_VOICE_TIME_TOOLS:
            raise ValueError(VOICE_TIME_DISABLED_REASON)
        # A semantic key also protects repeated intents with a different model tool_call_id.
        action_id = digest({"call": cid, "kind": kind, "meeting": getattr(args, "meeting_id", None),
                            "start": getattr(args, "start", None)})
        previous = repo.db.execute("SELECT * FROM voice_calendar_actions WHERE id=?", (action_id,)).fetchone()
        if previous and previous["status"] in ("synced", "pending"):
            return json.loads(previous["result"])
        if previous:
            return {"ok": False, "review": True, "message": "Operação em reconciliação. Não repita; o vendedor deve conferir a reserva existente."}
        data = self.consent(args, "slots" if kind == "book" else kind)
        base = self.bind_calendar(call, user)
        if kind != "book":
            if data.get("meeting_id") != args.meeting_id:
                raise ValueError("A confirmação se refere a outra reunião.")
            self.meeting(args.meeting_id, call)
        if kind != "cancel":
            if args.start not in data["slots"]:
                raise ValueError("Horário não pertence à oferta consultada.")
            dt = parse(args.start).astimezone(ZONE).replace(tzinfo=None)
            base._busy_cache = None
        repo.actor_for_call(cid, "book")
        with repo.db:
            repo.db.execute("INSERT OR IGNORE INTO voice_calendar_actions(id,call_id,kind,payload,status) VALUES (?,?,?,?,?)",
                            (action_id, cid, kind, encode(args.model_dump()), "running"))
        def pending_result(mid):
            return {"ok": False, "meeting_id": mid, "local_reserved": kind != "cancel",
                    "google_created": False, "google_cancelled": False, "pending": True,
                    "invitation_requested": False, "invitation_received": False, "attendee_accepted": False,
                    "meet_link": None, "message": "Operação local registrada. Aguarde confirmação do Google ou revisão do vendedor."}
        def link_pending(mid):
            repo.db.execute("UPDATE voice_calendar_actions SET meeting_id=?,status='pending',result=? WHERE id=?",
                            (mid, encode(pending_result(mid)), action_id))
        if kind == "cancel":
            # Operate on the identified meeting only, never cancel a newer replacement.
            with repo.atomic():
                self.meeting(args.meeting_id, call)
                repo.db.execute("UPDATE meetings SET active=0 WHERE id=?", (args.meeting_id,))
                repo.db.execute("UPDATE gf_calendar SET operation='cancel',status='pending',updated=? WHERE meeting_id=?", (stamp(), args.meeting_id))
                link_pending(args.meeting_id)
            mid = args.meeting_id
        else:
            if kind == "book" and repo.db.execute("SELECT 1 FROM meetings WHERE lead_id=? AND active=1 AND start<>?", (call["lead_id"], dt.isoformat())).fetchone():
                raise ValueError("Já há uma reunião ativa. Identifique-a e use reagendamento após confirmação.")
            try:
                base.reserve(call["lead_id"], dt.isoformat(), base.config(), source="real", attendee="",
                             authorization=lambda: repo.actor_for_call(cid, "book"), on_reserved=link_pending)
            except (ValueError, AccessError):
                # An availability/authorization failure before local commit made no remote write.
                # Keep any atomically linked reservation; only release a proven empty intent.
                with repo.db:
                    repo.db.execute("DELETE FROM voice_calendar_actions WHERE id=? AND meeting_id IS NULL AND status='running'", (action_id,))
                raise
            mid = repo.db.execute("SELECT id FROM meetings WHERE lead_id=? AND active=1 AND start=?", (call["lead_id"], dt.isoformat())).fetchone()[0]
        # Existing Google connector has stable event IDs, collision handling and conflict validation.
        repo.actor_for_call(cid, "book")
        base.sync_calendar(lead_id=call["lead_id"], authorization=lambda: repo.actor_for_call(cid, "book"))
        link = repo.db.execute("SELECT * FROM gf_calendar WHERE meeting_id=?", (mid,)).fetchone()
        synced = bool(link and link["status"] == "synced")
        result = {"ok": synced, "meeting_id": mid, "local_reserved": kind != "cancel",
                  "google_created": synced and kind != "cancel", "google_cancelled": synced and kind == "cancel",
                  "invitation_requested": False, "invitation_received": False, "attendee_accepted": False,
                  "meet_link": None, "pending": not synced,
                  "message": "Operação confirmada pelo Google." if synced else "Registro local pendente. O Google não confirmou; o vendedor precisa revisar."}
        if synced and kind != "cancel":
            reserved = repo.db.execute("SELECT start,end FROM meetings WHERE id=? AND active=1", (mid,)).fetchone()
            result.update({"confirmed_start": datetime.fromisoformat(reserved["start"]).replace(tzinfo=ZONE).isoformat(),
                           "confirmed_end": datetime.fromisoformat(reserved["end"]).replace(tzinfo=ZONE).isoformat(),
                           "timezone": "America/Sao_Paulo"})
        with repo.db:
            repo.db.execute("UPDATE voice_calendar_actions SET meeting_id=?,status=?,result=? WHERE id=?",
                            (mid, "synced" if synced else "pending", encode(result), action_id))
            repo.db.execute("UPDATE voice_calls SET next_action='seller_review' WHERE id=?", (cid,))
        return result

    def execute(self, name, args, call, user, lead):
        repo, cid = self.repo, self.cid
        if name in DISABLED_VOICE_TIME_TOOLS:
            raise ValueError(VOICE_TIME_DISABLED_REASON)
        if name == "lead_context":
            meetings = [dict(r) for r in repo.db.execute("SELECT id,start,end FROM meetings WHERE lead_id=? AND active=1", (lead["id"],))]
            quotes = [dict(r) for r in repo.db.execute("SELECT item_id,text FROM voice_transcripts WHERE call_id=? AND role='user' ORDER BY created DESC LIMIT 8", (cid,))]
            return {"ok": True, "name": lead["name"].split()[0] if lead["name"].strip() else "",
                    "company": lead["company"], "confirmed_need": lead["need"][:2000], "meetings": meetings,
                    "recent_quotes": quotes,
                    "test_mode": bool(call["is_test"]), "now": instant().astimezone(ZONE).isoformat(),
                    "timezone": "America/Sao_Paulo"}
        if name == "record_evidence":
            if args.certainty != "missing":
                evidence_quote(repo, cid, args.item_id, args.quote)
            elif args.value or args.quote or args.item_id:
                raise ValueError("Informação ausente deve ter valor e citação vazios.")
            with repo.db:
                repo.db.execute("INSERT OR REPLACE INTO voice_evidence VALUES (?,?,?,?,?,?,?)",
                    (cid, args.field, args.certainty, args.value, args.item_id, args.quote, iso()))
            return {"ok": True}
        if name == "available_slots":
            base = self.bind_calendar(call, user)
            slots = base.slots(base.config(), lead["id"])
            return {"ok": True, **self.offer("slots", {"slots": [datetime.fromisoformat(s).replace(tzinfo=ZONE).isoformat() for s in slots]})}
        if name == "prepare_meeting_change":
            base = self.bind_calendar(call, user)
            meeting = self.meeting(args.meeting_id, call)
            payload = {"meeting_id": meeting["id"], "current_start": meeting["start"], "operation": args.operation}
            if args.operation == "reschedule":
                payload["slots"] = [datetime.fromisoformat(s).replace(tzinfo=ZONE).isoformat() for s in base.slots(base.config(), lead["id"])]
            return {"ok": True, **self.offer(args.operation, payload)}
        if name in ("book_meeting", "reschedule_meeting", "cancel_meeting"):
            return self.calendar_action(name.split("_")[0], args, call, user)
        if name == "prepare_callback":
            when = parse(args.at)
            if when <= instant() or when > instant() + timedelta(days=90):
                raise ValueError("Retorno deve ser futuro, em até 90 dias. Esclareça o horário.")
            return {"ok": True, **self.offer("callback", {"at": iso(when), "permitted": permitted(when, Policy.model_validate_json(call["policy"]))})}
        if name == "request_callback":
            data = self.consent(args, "callback")
            when = parse(args.at)
            if iso(when) != data["at"] or when <= instant():
                raise ValueError("O retorno difere da oferta ou já passou. Esclareça e confirme novamente.")
            local = when.astimezone(ZONE)
            policy = Policy.model_validate_json(call["policy"])
            permitted_time = permitted(when, policy)
            with repo.db:
                repo.db.execute("UPDATE voice_calls SET callback_at=?,next_action=?,end_reason=? WHERE id=?",
                                (iso(when), "callback" if permitted_time else "human_review",
                                 "" if permitted_time else "Retorno solicitado fora da janela; não ajustado.", cid))
                repo.db.execute("UPDATE leads SET followup=?,updated=? WHERE id=?", (local.replace(tzinfo=None).isoformat(), stamp(), lead["id"]))
            return {"ok": permitted_time, "requested": iso(when), "scheduled": permitted_time, "review": not permitted_time}
        if name == "do_not_contact":
            evidence_quote(repo, cid, args.item_id, args.quote)
            if not re.search(r"(nao.*(contat|lig|telefon|mensag)|pare.*(lig|contat)|remov|retir|exclu)", compact(args.quote)):
                raise ValueError("Confirme o pedido explícito de não contato.")
            repo.block(cid)
            return {"ok": True, "blocked": True, "end_call": True}
        if name == "human_review":
            with repo.db:
                repo.db.execute("UPDATE voice_calls SET next_action='human_review',classification='human_review',end_reason=? WHERE id=?", (args.reason, cid))
            return {"ok": True, "live_transfer": False, "seller_review": True}
        if name == "record_result":
            value, reason = classification(repo, cid, args.classification)
            current = repo.call(cid)["next_action"]
            action = "no_interest" if value == "no_interest" else ("seller_review" if args.next_action != "none" else current)
            if current in ("do_not_contact", "callback", "human_review"):
                action = current
            with repo.db:
                count = repo.db.execute("SELECT count(*) FROM voice_evidence WHERE call_id=? AND certainty='confirmed'", (cid,)).fetchone()[0]
                repo.db.execute("UPDATE voice_calls SET classification=?,rationale=?,summary=?,next_action=?,useful=? WHERE id=?",
                                (value, reason, args.summary, action, int(count >= 2), cid))
            return {"ok": True, "classification": value, "reason": reason, "pipeline_changed": False}
        if name == "whatsapp_suggestion":
            evidence_quote(repo, cid, args.item_id, args.quote)
            if "whatsapp" not in compact(args.quote) or not re.search(r"\b(pode|sim|manda|envie|enviar|quero)\b", compact(args.quote)):
                raise ValueError("Registre autorização explícita para receber informações no WhatsApp.")
            repo.user(user, "message")
            whatsapp.schema(repo.base)
            connection = repo.db.execute("SELECT id FROM wa_connections WHERE owner_id=? ORDER BY id LIMIT 1", (user["id"],)).fetchone()
            if not connection:
                return {"ok": False, "error": "Sem conexão WhatsApp atribuída; o vendedor deve revisar."}
            _, text = whatsapp.render(repo.base, connection[0], args.category, lead["id"])
            return {"ok": True, "category": args.category, "text": text, "sent": False,
                    "message": "Sugestão para revisão. Use a confirmação de envio no fluxo existente do WhatsApp."}
        if name == "end_conversation":
            with repo.db:
                repo.db.execute("UPDATE voice_calls SET end_reason=CASE WHEN end_reason='' THEN ? ELSE end_reason END WHERE id=?", (args.reason, cid))
                if args.reason in ("wrong_person", "poor_audio", "human_requested"):
                    repo.db.execute("UPDATE voice_calls SET next_action='human_review' WHERE id=?", (cid,))
            return {"ok": True, "end_call": True}
        raise ValueError("Ferramenta não permitida.")
