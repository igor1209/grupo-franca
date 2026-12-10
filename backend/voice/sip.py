"""Ligação por SIP: a OpenAI (API Live) origina a chamada pelo tronco da operadora e fala com a pessoa.
Aqui só se pede a chamada e se acompanha o resultado; nenhuma ponte de áudio própria."""
import asyncio
import json

import httpx
from websockets.asyncio.client import connect

from .policy import phone

API = "https://api.openai.com/v1/live/sessions"
NEEDED = ("GF_VOICE_OPENAI_API_KEY", "GF_VOICE_TRUNK_URL", "GF_VOICE_TRUNK_USER", "GF_VOICE_TRUNK_PASSWORD", "GF_VOICE_FROM")
SECRETS = ("GF_VOICE_OPENAI_API_KEY", "GF_VOICE_TRUNK_PASSWORD")


class SipError(Exception):
    pass


def _scrub(text, env):
    for name in SECRETS:
        if env.get(name):
            text = text.replace(env[name], "***")
    return text


async def originate(to, env, instructions, http=None, model="gpt-live-1.1", voice="bossa"):
    """Pede uma ligação de TESTE para `to`. Só sai com a trava aberta e para número da lista de teste."""
    from . import config
    if config.TELEPHONY_HOLD:
        raise SipError("Telefonia travada: defina GF_VOICE_TELEPHONY=on no ambiente do serviço.")
    to = phone(to)
    allowed = [phone(n) for n in env.get("GF_VOICE_TEST_PHONES", "").split(",") if n.strip()]
    if to not in allowed:
        raise SipError("Este número não está na lista de teste (GF_VOICE_TEST_PHONES).")
    missing = [name for name in NEEDED if not env.get(name)]
    if missing:
        raise SipError("Faltam variáveis: " + ", ".join(missing))
    if not env["GF_VOICE_TRUNK_URL"].startswith("sips:"):
        raise SipError("GF_VOICE_TRUNK_URL precisa usar TLS (comece com sips:).")
    body = {"transport": {"type": "sip", "destination": to, "trunk": {
                "provider_url": env["GF_VOICE_TRUNK_URL"],
                "auth": {"type": "digest", "username": env["GF_VOICE_TRUNK_USER"], "password": env["GF_VOICE_TRUNK_PASSWORD"]},
                "caller_number": phone(env["GF_VOICE_FROM"])}},
            "session": {"model": model, "instructions": instructions, "audio": {"output": {"voice": voice}}}}
    async with (http or httpx.AsyncClient(timeout=20)) as client:
        response = await client.post(API, json=body, headers={"Authorization": "Bearer " + env["GF_VOICE_OPENAI_API_KEY"]})
    if response.status_code not in (200, 201):
        raise SipError(f"OpenAI recusou a ligação (HTTP {response.status_code}): " + _scrub(response.text[:300], env))
    return response.json()["session"]["id"]


async def watch(session_id, env, seconds=120, emit=print):
    """Mostra os eventos do toque ao fim e desliga sozinho após `seconds` (teto de custo)."""
    headers = {"Authorization": "Bearer " + env["GF_VOICE_OPENAI_API_KEY"]}
    async def listen():
        async with connect(f"wss://api.openai.com/v1/live/sessions/{session_id}/attach", additional_headers=headers) as ws:
            async for raw in ws:
                event = json.loads(raw)
                kind = event.get("type", "")
                if kind.startswith("transport."):
                    emit(kind + ("  " + _scrub(json.dumps({k: v for k, v in event.items() if k != "type"}, ensure_ascii=False)[:400], env) if kind == "transport.failed" else ""))
                    if kind in ("transport.failed", "transport.ended"):
                        return
    try:
        await asyncio.wait_for(listen(), seconds)
    except asyncio.TimeoutError:
        emit("tempo limite do teste; desligando")
    finally:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(f"{API}/{session_id}/hangup", headers=headers)
