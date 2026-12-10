"""Authenticated local-panel routes. Existing session, origin and CSRF checks apply."""
from datetime import timedelta
import re
from ..database import sqlite3

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from ..team import AccessError
from .policy import instant, parse
from .store import VoiceStore
from .providers import TwilioPhone


def install(app, path, provider_factory=TwilioPhone):
    @app.get("/api/voice")
    def listing(request: Request, start: str = "", end: str = "", owner: str = "", campaign: str = ""):
        repo = VoiceStore(path())
        try:
            from .config import TELEPHONY_HOLD, configuration_status
            result = repo.listing(request.state.user, start or None, end or None, owner or None, campaign or None)
            result["telephony_hold"] = TELEPHONY_HOLD
            result["configuration_status"] = configuration_status(repo.env)
            return result
        except AccessError as exc:
            return JSONResponse({"error": str(exc)}, 403)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, 400)
        finally:
            repo.close()

    @app.get("/api/voice/calls/{cid}")
    def detail(cid: str, request: Request):
        repo = VoiceStore(path())
        try:
            return repo.detail(request.state.user, cid)
        except AccessError as exc:
            return JSONResponse({"error": str(exc)}, 403)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, 404)
        finally:
            repo.close()

    @app.post("/api/voice/{operation}")
    def action(operation: str, data: dict, request: Request):
        repo = VoiceStore(path())
        user = request.state.user
        from .config import TELEPHONY_HOLD
        if TELEPHONY_HOLD and ((operation == "activation" and data.get("enabled")) or
                (operation == "campaign" and data.get("operation") == "start") or
                (operation == "task" and data.get("operation") == "resume")):
            repo.close()
            return JSONResponse({"error": "Telefonia bloqueada nesta entrega. Use Testar voz no navegador."}, 400)
        try:
            if operation == "preview":
                return repo.preview(user, data.get("ids"), data.get("is_test") is True)
            if operation == "enqueue":
                return repo.enqueue(user, data.get("preview_id"), data.get("confirmed"), data.get("name", "Discagem selecionada"))
            if operation == "task":
                return repo.task_control(user, data.get("id"), data.get("operation"))
            if operation == "cancel-campaign":
                return repo.cancel_campaign(user, data.get("id"))
            if operation == "campaign":
                return repo.campaign_control(user, data.get("id"), data.get("operation"))
            if operation == "policy":
                return repo.save_policy(user, data)
            if operation == "version":
                return repo.save_version(user, data.get("content"), data.get("approved"))
            if operation == "activation":
                return repo.activate(user, data.get("enabled"))
            if operation == "clear-fault":
                return repo.clear_fault(user)
            if operation == "verify-test":
                return repo.verify_test(user, data.get("id"), data.get("confirmed"))
            if operation == "review":
                return repo.review(user, data.get("id"), data.get("classification"), data.get("stage", ""), data.get("reason", ""))
            if operation == "manual":
                return repo.manual_attempt(user, data.get("lead_id"), data.get("at"), data.get("key"), data.get("note"))
            if operation == "end-call":
                call = repo.scoped_call(user, data.get("id"))
                if data.get("confirmed") is not True or not call["active"] or not call["provider_sid"]:
                    raise ValueError("Confirme o encerramento de uma ligação ativa com identificador do provedor.")
                provider_factory(repo.env).end(call["provider_sid"])
                with repo.db:
                    repo.db.execute("UPDATE voice_calls SET next_action='human_review',end_reason='Encerramento solicitado pelo operador.' WHERE id=?", (call["id"],))
                    repo.audit("end_requested", user["id"], call["id"])
                return {"ok": True, "message": "Encerramento solicitado. Aguarde a confirmação técnica do provedor."}
            if operation == "reconcile":
                repo.user(user, "manager")
                call = repo.scoped_call(user, data.get("id"))
                sid = data.get("sid") or call["provider_sid"]
                if not isinstance(sid, str) or not re.fullmatch(r"CA[0-9a-fA-F]{32}", sid) or data.get("confirmed") is not True:
                    raise ValueError("Confira o SID no provedor e confirme a associação. Não rediscaremos.")
                remote = provider_factory(repo.env).fetch(sid)
                if remote["phone"] != call["phone"] or remote["from_number"] != call["from_number"] or not remote["created"] or abs(parse(remote["created"]) - parse(call["created"])) > timedelta(minutes=2):
                    raise ValueError("O registro externo não corresponde ao telefone, origem e horário desta solicitação.")
                repo.bind_sid(call["id"], sid)
                repo.apply_event(call["id"], "manual-reconcile:" + remote["status"], remote["status"], remote)
                with repo.db:
                    repo.audit("provider_reconciled", user["id"], call["id"])
                return {"ok": True, "status": remote["status"]}
            raise ValueError("Ação de voz desconhecida.")
        except AccessError as exc:
            return JSONResponse({"error": str(exc)}, 403)
        except ValidationError:
            return JSONResponse({"error": "Campos inválidos. Confira os limites e os formatos informados."}, 400)
        except (ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc) if isinstance(exc, ValueError) else "Campos inválidos."}, 400)
        except sqlite3.IntegrityError:
            return JSONResponse({"error": "Telefone ou ação já está na fila. Atualize os dados antes de tentar."}, 409)
        except Exception:
            return JSONResponse({"error": "A operação não foi confirmada. Confira o provedor ou peça revisão ao gerente."}, 502)
        finally:
            repo.close()
