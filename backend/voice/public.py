"""Dedicated signed provider ingress. This ASGI application exposes no panel or login."""
import asyncio
from collections import OrderedDict
from datetime import timedelta
import os
from pathlib import Path
import re
import time
from urllib.parse import parse_qsl, urlsplit
from xml.etree.ElementTree import Element, SubElement, tostring

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import FormData
from twilio.request_validator import RequestValidator

from .config import environment, settings
from .policy import instant, parse, phone, Policy
from .store import VoiceStore, digest
from .stream import AudioBridge


def database_path():
    base = Path(os.getenv("GF_SDR_DATA_DIR") or Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "GrupoFrancaSDR")
    return base / "sdr.sqlite3"


def twiml(base, cid, connect=True):
    root = Element("Response")
    if connect:
        connection = SubElement(root, "Connect")
        SubElement(connection, "Stream", url=base.replace("https://", "wss://", 1) + "/twilio/media/" + cid + "/")
        say = SubElement(root, "Say", language="pt-BR")
        say.text = "Não foi possível continuar a ligação. A equipe do Grupo França revisará o atendimento. Obrigado."
    SubElement(root, "Hangup")
    return tostring(root, encoding="unicode")


def incoming_twiml(forward_to):
    """Chamada recebida: com número de redirecionamento válido, toca no celular do dono; sem ele, avisa e desliga."""
    root = Element("Response")
    if forward_to:
        SubElement(root, "Dial", timeout="25").text = forward_to
        say = SubElement(root, "Say", language="pt-BR")
        say.text = "Não foi possível completar a ligação. Tente novamente mais tarde."
    else:
        say = SubElement(root, "Say", language="pt-BR")
        say.text = "O atendimento do Grupo França não está disponível no momento. Obrigado."
    SubElement(root, "Hangup")
    return tostring(root, encoding="unicode")


class RateLimit:
    def __init__(self):
        self.entries = OrderedDict()

    def allow(self, key, maximum=120):
        now = time.monotonic()
        since, count = self.entries.pop(key, (now, 0))
        if now - since >= 60:
            since, count = now, 0
        self.entries[key] = (since, count + 1)
        while len(self.entries) > 1024:
            self.entries.popitem(last=False)
        return count < maximum


def create_app(path=None, env=None, bridge_factory=AudioBridge):
    application = FastAPI(title="Grupo França · Entrada de voz", docs_url=None, redoc_url=None, openapi_url=None)
    limiter = RateLimit()
    get_path = path if callable(path) else (lambda: path or database_path())
    get_env = lambda: environment() if env is None else env

    def signature_valid(scope, params, websocket=False):
        cfg = get_env()
        if not cfg.get("GF_VOICE_TWILIO_AUTH_TOKEN") or scope.query_params:
            return False
        base = settings(cfg)["public_url"]
        origin = urlsplit(base)
        if origin.scheme != "https" or not origin.hostname or origin.username or origin.password or origin.query or origin.fragment or origin.path not in ("", "/"):
            return False
        url = base + scope.url.path
        signature = scope.headers.get("x-twilio-signature", "")
        validator = RequestValidator(cfg["GF_VOICE_TWILIO_AUTH_TOKEN"])
        # WSS is transported by an HTTPS Upgrade. Only these two canonical forms,
        # derived from server config, are accepted; never trust forwarded headers.
        urls = [url, url.replace("https://", "wss://", 1)] if websocket else [url]
        return any(validator.validate(value, params, signature) for value in urls)

    async def validated_form(request):
        if not limiter.allow(request.client.host if request.client else "provider"):
            return None, JSONResponse({"error": "Limite de requisições."}, 429)
        if request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
            return None, JSONResponse({"error": "Formato inválido."}, 415)
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > 16384:
                return None, JSONResponse({"error": "Solicitação excede o limite."}, 413)
        try:
            pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=128)
            params = FormData(pairs)
            if not signature_valid(request, params):
                return None, JSONResponse({"error": "Assinatura inválida."}, 403)
            for key in ("AccountSid", "CallSid", "From", "To", "CallStatus", "SequenceNumber"):
                if len(params.getlist(key)) > 1:
                    raise ValueError()
            if params.get("AccountSid") != get_env().get("GF_VOICE_TWILIO_ACCOUNT_SID"):
                raise ValueError()
            if not re.fullmatch(r"CA[0-9a-fA-F]{32}", params.get("CallSid", "")):
                raise ValueError()
            return dict(params), None
        except (ValueError, UnicodeError):
            return None, JSONResponse({"error": "Evento inválido."}, 400)

    def associate(repo, cid, data):
        with repo.atomic():
            call = repo.call(cid)
            if not call or data.get("From") != call["from_number"] or data.get("To") != call["phone"]:
                raise ValueError("Unbound call")
            if call["provider_sid"] and call["provider_sid"] != data["CallSid"]:
                raise ValueError("Mismatched SID")
            if not call["provider_sid"]:
                if not call["active"] or instant() - parse(call["created"]) > timedelta(minutes=15):
                    raise ValueError("Expired association")
                repo.db.execute("UPDATE voice_calls SET provider_sid=? WHERE id=?", (data["CallSid"], cid))
            return repo.call(cid)

    async def handle(request, cid, answer=False):
        params, error = await validated_form(request)
        if error:
            return error
        if not re.fullmatch(r"[a-f0-9]{32}", cid) or not Path(get_path()).exists():
            return JSONResponse({"error": "Ligação não encontrada."}, 404)
        def work():
            repo = VoiceStore(get_path(), get_env())
            try:
                call = associate(repo, cid, params)
                if answer:
                    if not call["active"] or call["stream_claimed"] or call["stream_ended"]:
                        return twiml(settings(repo.env)["public_url"], cid, False)
                    repo.actor_for_call(cid)
                    answered = params.get("AnsweredBy", "unknown")
                    if answered not in ("human", "machine_start", "machine_end_beep", "machine_end_silence", "machine_end_other", "fax", "unknown"):
                        answered = "unknown"
                    with repo.db:
                        repo.db.execute("UPDATE voice_calls SET answered_by=? WHERE id=?", (answered, cid))
                    return twiml(settings(repo.env)["public_url"], cid, not (answered.startswith("machine") or answered == "fax"))
                status = params.get("CallStatus", "")
                seq = int(params["SequenceNumber"]) if "SequenceNumber" in params else None
                if seq is not None and not 0 <= seq <= 1000:
                    raise ValueError()
                key = "status:" + str(seq) if seq is not None else "status:" + digest(params)
                repo.apply_event(cid, key, status, {"duration": params.get("CallDuration", 0), "error_code": params.get("ErrorCode", "")}, seq)
                return None
            finally:
                repo.close()
        try:
            xml = await asyncio.to_thread(work)
            return Response(xml, media_type="application/xml") if answer else Response(status_code=204)
        except Exception:
            # Webhook payload/credential exceptions must never be logged or returned.
            return Response(twiml("", cid, False), status_code=200, media_type="application/xml") if answer else JSONResponse({"error": "Evento não associado à ligação."}, 409)

    @application.post("/twilio/incoming")
    async def incoming(request: Request):
        params, error = await validated_form(request)
        if error:
            return error
        cfg = get_env()
        if params.get("To") != cfg.get("GF_VOICE_FROM"):
            return JSONResponse({"error": "Número não atendido."}, 404)
        from . import config as voice_config
        forward = ""
        if not voice_config.TELEPHONY_HOLD:
            candidate = cfg.get("GF_VOICE_FORWARD_TO", "")
            try:
                forward = candidate if candidate and phone(candidate) == candidate else ""
            except ValueError:
                forward = ""
        return Response(incoming_twiml(forward), media_type="application/xml")

    @application.post("/twilio/status/{cid}")
    async def status(cid: str, request: Request):
        return await handle(request, cid)

    @application.post("/twilio/answer/{cid}")
    async def answer(cid: str, request: Request):
        return await handle(request, cid, True)

    @application.websocket("/twilio/media/{cid}/")
    async def media(websocket: WebSocket, cid: str):
        if not limiter.allow(websocket.client.host if websocket.client else "provider", 120) or not signature_valid(websocket, {}, True):
            await websocket.close(code=1008)
            return
        def claim():
            if not re.fullmatch(r"[a-f0-9]{32}", cid) or not Path(get_path()).exists():
                return False
            repo = VoiceStore(get_path(), get_env())
            try:
                with repo.atomic():
                    call, _, _ = repo.actor_for_call(cid)
                    if not call["provider_sid"] or call["stream_claimed"] or call["answered_by"].startswith("machine"):
                        return False
                    policy = Policy.model_validate_json(call["policy"])
                    if instant() - parse(call["created"]) > timedelta(seconds=policy.ring_seconds + policy.max_seconds + 60):
                        return False
                    return repo.db.execute("UPDATE voice_calls SET stream_claimed=1 WHERE id=? AND stream_claimed=0", (cid,)).rowcount == 1
            finally:
                repo.close()
        try:
            accepted = await asyncio.to_thread(claim)
        except Exception:
            accepted = False
        if not accepted:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        await bridge_factory(get_path(), cid, websocket, env=get_env()).run()

    return application


app = create_app()
