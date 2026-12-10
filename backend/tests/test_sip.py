import asyncio
import json
import unittest
from unittest.mock import patch

import httpx

from backend.voice import sip

ENV = {
    "GF_VOICE_OPENAI_API_KEY": "sk-test-offline-key-0000000000",
    "GF_VOICE_TRUNK_URL": "sips:sip.trunk.example.test:5061",
    "GF_VOICE_TRUNK_USER": "tronco-usuario",
    "GF_VOICE_TRUNK_PASSWORD": "senha-do-tronco-123",
    "GF_VOICE_FROM": "+5581900000001",
    "GF_VOICE_TEST_PHONES": "+5581999990000",
}


def run(coro):
    return asyncio.run(coro)


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class SipOriginateTests(unittest.TestCase):
    def test_stays_locked_while_the_telephony_hold_is_on(self):
        with patch("backend.voice.config.TELEPHONY_HOLD", True):
            with self.assertRaisesRegex(sip.SipError, "travada"):
                run(sip.originate("+5581999990000", ENV, "oi", client(lambda r: httpx.Response(200))))

    def test_only_calls_numbers_in_the_test_list(self):
        with patch("backend.voice.config.TELEPHONY_HOLD", False):
            with self.assertRaisesRegex(sip.SipError, "lista de teste"):
                run(sip.originate("+5581988887777", ENV, "oi", client(lambda r: httpx.Response(200))))

    def test_names_missing_settings_without_values(self):
        with patch("backend.voice.config.TELEPHONY_HOLD", False):
            with self.assertRaises(sip.SipError) as ctx:
                run(sip.originate("+5581999990000", {**ENV, "GF_VOICE_TRUNK_PASSWORD": ""}, "oi", client(lambda r: httpx.Response(200))))
        self.assertIn("GF_VOICE_TRUNK_PASSWORD", str(ctx.exception))
        self.assertNotIn(ENV["GF_VOICE_OPENAI_API_KEY"], str(ctx.exception))

    def test_requires_a_tls_trunk(self):
        with patch("backend.voice.config.TELEPHONY_HOLD", False):
            with self.assertRaisesRegex(sip.SipError, "sips:"):
                run(sip.originate("+5581999990000", {**ENV, "GF_VOICE_TRUNK_URL": "sip:sip.trunk.example.test"}, "oi", client(lambda r: httpx.Response(200))))

    def test_sends_the_call_to_the_trunk_and_returns_the_session(self):
        seen = {}

        def handler(request):
            seen["url"], seen["auth"] = str(request.url), request.headers["authorization"]
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"session": {"id": "live_abc"}})

        with patch("backend.voice.config.TELEPHONY_HOLD", False):
            session = run(sip.originate("+5581999990000", ENV, "Fale em português.", client(handler)))
        self.assertEqual(session, "live_abc")
        self.assertEqual(seen["url"], "https://api.openai.com/v1/live/sessions")
        self.assertEqual(seen["auth"], "Bearer " + ENV["GF_VOICE_OPENAI_API_KEY"])
        transport = seen["body"]["transport"]
        self.assertEqual(transport["type"], "sip")
        self.assertEqual(transport["destination"], "+5581999990000")
        self.assertEqual(transport["trunk"]["provider_url"], ENV["GF_VOICE_TRUNK_URL"])
        self.assertEqual(transport["trunk"]["auth"], {"type": "digest", "username": "tronco-usuario", "password": "senha-do-tronco-123"})
        self.assertEqual(transport["trunk"]["caller_number"], "+5581900000001")
        self.assertEqual(seen["body"]["session"]["instructions"], "Fale em português.")

    def test_accepts_201_created_as_success(self):
        with patch("backend.voice.config.TELEPHONY_HOLD", False):
            session = run(sip.originate("+5581999990000", ENV, "oi", client(lambda r: httpx.Response(201, json={"session": {"id": "live_x"}}))))
        self.assertEqual(session, "live_x")

    def test_provider_errors_never_echo_the_secrets(self):
        body = "bad trunk senha-do-tronco-123 key sk-test-offline-key-0000000000"
        with patch("backend.voice.config.TELEPHONY_HOLD", False):
            with self.assertRaises(sip.SipError) as ctx:
                run(sip.originate("+5581999990000", ENV, "oi", client(lambda r: httpx.Response(400, text=body))))
        message = str(ctx.exception)
        self.assertIn("400", message)
        self.assertNotIn("senha-do-tronco-123", message)
        self.assertNotIn("sk-test-offline-key-0000000000", message)


if __name__ == "__main__":
    unittest.main()
