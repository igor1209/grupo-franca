"""Small provider contracts. Never retry a call-creation POST of uncertain outcome."""
from contextlib import asynccontextmanager
import asyncio
import json
from typing import Protocol
from urllib.parse import quote

from twilio.base.exceptions import TwilioRestException
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client
from websockets.asyncio.client import connect

from .config import settings, environment, prompt
from .policy import Policy, parse


class CreationError(Exception):
    def __init__(self, category):
        self.category = category
        super().__init__(category)


def check_realtime_capacity(call, version, env):
    """Validate a Realtime session before dialing; never request generated speech."""
    async def verify():
        async with OpenAIRealtime(env).connection(call) as socket:
            await socket.send(json.dumps(OpenAIRealtime.session(call, version, [])))
            for _ in range(20):
                event = json.loads(await socket.recv())
                if event.get("type") == "session.updated":
                    return
                if event.get("type") == "error":
                    raise ValueError("Realtime unavailable")
            raise ValueError("Realtime session not acknowledged")
    asyncio.run(asyncio.wait_for(verify(), timeout=12))


class Telephony(Protocol):
    def create(self, call: dict) -> str: ...
    def fetch(self, sid: str) -> dict: ...
    def candidates(self, call: dict) -> list[dict]: ...
    def end(self, sid: str) -> None: ...


class TwilioPhone:
    def __init__(self, env=None):
        self.env = environment() if env is None else env
        self.client = Client(self.env["GF_VOICE_TWILIO_ACCOUNT_SID"],
                             self.env["GF_VOICE_TWILIO_AUTH_TOKEN"],
                             http_client=TwilioHttpClient(timeout=10, max_retries=0))

    def create(self, call):
        base = settings(self.env)["public_url"]
        policy = Policy.model_validate_json(call["policy"])
        try:
            result = self.client.calls.create(
                to=call["phone"], from_=call["from_number"],
                url=base + "/twilio/answer/" + call["id"], method="POST",
                status_callback=base + "/twilio/status/" + call["id"],
                status_callback_method="POST",
                status_callback_event=["initiated", "ringing", "answered", "completed"],
                timeout=policy.ring_seconds, time_limit=policy.max_seconds,
                record=False, machine_detection="Enable", async_amd=False,
                machine_detection_timeout=15)
            return result.sid
        except TwilioRestException as exc:
            if exc.status in (401, 403):
                raise CreationError("configuration") from None
            if exc.status == 429:
                raise CreationError("transient") from None
            if 400 <= exc.status < 500:
                raise CreationError("invalid_number" if exc.code == 21211 else "configuration") from None
            raise CreationError("unknown") from None
        except Exception:
            # Timeout/connection reset may happen after Twilio accepted the POST.
            raise CreationError("unknown") from None

    @staticmethod
    def public(row):
        return {"sid": row.sid, "status": row.status, "duration": row.duration or 0,
                "price": row.price, "price_unit": row.price_unit,
                "phone": row.to, "from_number": row.from_,
                "created": row.date_created.isoformat() if row.date_created else None}

    def fetch(self, sid):
        return self.public(self.client.calls(sid).fetch())

    def candidates(self, call):
        # Listing cannot prove non-creation and is never used to authorize another dial.
        rows = self.client.calls.list(to=call["phone"], from_=call["from_number"],
                                      start_time_after=parse(call["created"]), limit=50)
        return [self.public(row) for row in rows]

    def end(self, sid):
        self.client.calls(sid).update(status="completed")


class OpenAIRealtime:
    def __init__(self, env=None):
        self.env = environment() if env is None else env

    @asynccontextmanager
    async def connection(self, call):
        # GA API, not the obsolete beta session/audio schema. TLS and inherited proxy stay enabled.
        async with connect("wss://api.openai.com/v1/realtime?model=" + quote(call["model"], safe=""),
                           additional_headers={"Authorization": "Bearer " + self.env["GF_VOICE_OPENAI_API_KEY"]},
                           open_timeout=10, close_timeout=3, max_size=262144, max_queue=16,
                           ping_interval=20, ping_timeout=20) as socket:
            yield socket

    @staticmethod
    def session(call, version, tools):
        return {"type": "session.update", "session": {
            "type": "realtime", "model": call["model"], "output_modalities": ["audio"],
            "instructions": prompt(version), "max_output_tokens": 1024,
            "audio": {
                "input": {"format": {"type": "audio/pcmu"},
                          "transcription": {"model": call.get("transcription_model", "gpt-transcribe"), "languages": ["pt"]},
                          "turn_detection": {"type": "server_vad", "threshold": 0.5,
                                             "prefix_padding_ms": 300, "silence_duration_ms": 600,
                                             "create_response": True, "interrupt_response": True}},
                "output": {"format": {"type": "audio/pcmu"}, "voice": call["voice"]}},
            "tools": tools, "tool_choice": "auto"}}
