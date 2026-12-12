"""Luiza / GPT-Live WebRTC session exchange (no network, no real key)."""
import asyncio
import json
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.voice import live
from test_voice_access import CONTENT

OFFER = "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\n"
ANSWER = "v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\ns=answer\r\n"
ORIGIN = {"origin": "http://127.0.0.1:8780"}
DBPATH = None


def setUpModule():
    # Stopping a conversation writes one row, so even the doubles need a throwaway database.
    global DBPATH, _TEMP
    import tempfile
    from pathlib import Path
    _TEMP = tempfile.TemporaryDirectory()
    DBPATH = Path(_TEMP.name) / "sdr.sqlite3"


def tearDownModule():
    _TEMP.cleanup()


def mock_client(status=201, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json={"session": {"id": "s_1"}, "transport": {"type": "webrtc", "sdp": ANSWER}})
    return lambda: httpx.Client(transport=httpx.MockTransport(handler))


class PayloadTests(unittest.TestCase):
    def test_payload_has_luiza_voice_and_webrtc_transport(self):
        payload = live.build_payload("gpt-live-1.1", "bossa", CONTENT, OFFER)
        self.assertEqual(payload["session"]["model"], "gpt-live-1.1")
        self.assertEqual(payload["session"]["audio"]["output"]["voice"], "bossa")
        self.assertEqual(payload["transport"], {"type": "webrtc", "sdp": OFFER})
        self.assertIn("Luiza, com Z", payload["session"]["instructions"])
        self.assertIn("assistente virtual", payload["session"]["instructions"])
        self.assertIn("excelência", payload["session"]["instructions"])

    def test_settings_validate_model_and_voice(self):
        self.assertEqual(live.live_settings({}), ("gpt-live-1.1", "bossa"))
        with self.assertRaises(ValueError):
            live.live_settings({"GF_LIVE_VOICE": "nope"})
        with self.assertRaises(ValueError):
            live.live_settings({"GF_LIVE_MODEL": "gpt-realtime-2.1"})


class RouteTests(unittest.TestCase):
    def setUp(self):
        live._ACTIVE.clear()
        live._DAILY.clear()
        self.app = FastAPI()
        self.seen = []
        live.install(self.app, lambda: DBPATH, lambda: "tok", mock_client(seen=self.seen))
        self.client = TestClient(self.app)
        self.env = {"GF_VOICE_OPENAI_API_KEY": "sk-test-secret-key-0000000000"}
        patcher = patch.object(live, "snapshot", return_value={"id": 7, "version_id": 1, "content": CONTENT})
        self.addCleanup(patcher.stop)
        patcher.start()
        env = patch.object(live, "environment", lambda: self.env)
        self.addCleanup(env.stop)
        env.start()

    def post(self, **kw):
        return self.client.post("/api/voice-live/session", json={"sdp": OFFER}, headers=ORIGIN, **kw)

    def test_exchange_returns_answer_and_never_the_key(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["sdp"], ANSWER)
        self.assertNotIn("sk-test", response.text)
        self.assertEqual(self.seen[0].headers["authorization"], "Bearer " + self.env["GF_VOICE_OPENAI_API_KEY"])

    def test_wrong_origin_is_refused_without_calling_openai(self):
        response = self.client.post("/api/voice-live/session", json={"sdp": OFFER},
                                    headers={"origin": "https://evil.example"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.seen)

    def test_single_session_until_stop(self):
        cid = self.post().json()["cid"]
        self.assertEqual(self.post().status_code, 400)
        self.client.post("/api/voice-live/stop", json={"cid": cid, "latency_ms": [1400, "x", -5]}, headers=ORIGIN)
        self.assertEqual(self.post().status_code, 200)

    def test_daily_session_limit_per_user(self):
        self.env = {**self.env, "GF_LIVE_DAILY_LIMIT": "2"}
        for _ in range(2):
            cid = self.post().json()["cid"]
            self.client.post("/api/voice-live/stop", json={"cid": cid}, headers=ORIGIN)
        limited = self.post()
        self.assertEqual(limited.status_code, 429)
        self.assertIn("Limite diário", limited.json()["error"])
        self.assertEqual(len(self.seen), 2)

    def test_locked_database_is_503_json_and_stop_accepts_bad_json(self):
        with patch.object(live, "snapshot", side_effect=live.sqlite3.OperationalError("database is locked")):
            busy = self.post()
            stopped = self.client.post("/api/voice-live/stop", content=b"{", headers={**ORIGIN, "content-type": "application/json"})
        self.assertEqual(busy.status_code, 503)
        self.assertIn("error", busy.json())
        self.assertEqual(stopped.status_code, 503)
        bad = self.client.post("/api/voice-live/stop", content=b"{", headers={**ORIGIN, "content-type": "application/json"})
        self.assertEqual(bad.status_code, 200)

    def test_missing_key_invalid_offer_and_provider_failure(self):
        self.env = {}
        self.assertEqual(self.post().status_code, 400)
        self.env = {"GF_VOICE_OPENAI_API_KEY": "sk-test-secret-key-0000000000"}
        bad = self.client.post("/api/voice-live/session", json={"sdp": "x"}, headers=ORIGIN)
        self.assertEqual(bad.status_code, 400)
        app = FastAPI()
        live.install(app, lambda: DBPATH, lambda: "tok", mock_client(status=401))
        failed = TestClient(app).post("/api/voice-live/session", json={"sdp": OFFER}, headers=ORIGIN)
        self.assertEqual(failed.status_code, 400)
        self.assertNotIn("sk-test", failed.text)
        self.assertFalse(live._ACTIVE)


class CorrelationAndTimelineTests(RouteTests):
    def test_session_returns_correlation_id_and_logs_timeline_without_content(self):
        cid = self.post().json()["cid"]
        self.assertRegex(cid, r"^[0-9a-f]{12}$")
        events = [[0, "session.started"], [900, "session.input_transcript.delta"],
                  [6100, "session.delegation.created"], [7, "<script>x</script>"], ["a", "error"]]
        with self.assertLogs(live.AUDIO_LOG, "INFO") as logs:
            self.client.post("/api/voice-live/stop", headers=ORIGIN,
                             json={"cid": cid, "latency_ms": [1200], "events": events, "answered_delegations": 1})
        text = "\n".join(logs.output)
        self.assertIn("cid=" + cid, text)
        self.assertIn("session.delegation.created", text)
        self.assertNotIn("<script>", text)
        self.assertIn("answered_delegations=1", text)

    def test_stop_with_foreign_cid_does_not_release_the_active_session(self):
        self.post()
        self.client.post("/api/voice-live/stop", headers=ORIGIN, json={"cid": "ffffffffffff"})
        self.assertEqual(self.post().status_code, 400)

    def test_instructions_forbid_tools_and_privilege_by_claim(self):
        text = live.build_payload("gpt-live-1.1", "bossa", CONTENT, OFFER)["session"]["instructions"]
        self.assertIn("NÃO HÁ FERRAMENTAS", text)
        self.assertIn("CEO", text)
        self.assertIn("não concede", text)


class MainWiringTests(unittest.TestCase):
    def test_route_is_mounted_behind_the_token_gate(self):
        from backend import main
        paths={getattr(r,'path','') for r in main.app.routes}
        self.assertIn('/api/voice-live/session',paths)
        self.assertIn('/api/voice-live/stop',paths)
        response = TestClient(main.app).post("/api/voice-live/session", json={"sdp": OFFER}, headers=ORIGIN)
        self.assertIn(response.status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()


class SlowProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_openai_exchange_does_not_freeze_the_server(self):
        """The blocking HTTP call must not run on the event loop that serves every other request."""
        import asyncio
        import time
        live._ACTIVE.clear()
        app = FastAPI()
        live.install(app, lambda: "db", lambda: "tok")
        gaps = []

        async def ticker():
            for _ in range(20):
                start = time.perf_counter()
                await asyncio.sleep(0.02)
                gaps.append(time.perf_counter() - start)

        def slow_exchange(*args, **kwargs):
            time.sleep(0.5)
            return ANSWER, None

        with patch.object(live, "snapshot", return_value={"id": 7, "version_id": 1, "content": CONTENT}), \
                patch.object(live, "environment", lambda: {"GF_VOICE_OPENAI_API_KEY": "sk-test-secret-key-0000000000"}), \
                patch.object(live, "exchange", slow_exchange):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                task = asyncio.create_task(ticker())
                await asyncio.sleep(0.05)
                response = await client.post("/api/voice-live/session", json={"sdp": OFFER}, headers=ORIGIN)
                await task
        self.assertEqual(response.status_code, 200)
        self.assertLess(max(gaps), 0.25, "the event loop was blocked while waiting for OpenAI")


COMPLETED = {"type": "response.event", "event_id": "done_1", "event": {"type": "response.completed"}}
FUNCTION_CALL = {"type": "response.event", "event_id": "evt_1", "delegation_id": "d1", "event": {
    "type": "response.output_item.done",
    "item": {"type": "function_call", "call_id": "call_1", "name": "record_info",
             "arguments": '{"field":"difficulty","value":"Perde clientes por demora no atendimento"}'}}}


class ToolPayloadTests(unittest.TestCase):
    def test_tools_only_appear_when_a_delegate_model_is_given(self):
        plain = live.build_payload("gpt-live-1.1", "bossa", CONTENT, OFFER)
        self.assertNotIn("delegation", plain["session"])
        self.assertIn("NÃO HÁ FERRAMENTAS", plain["session"]["instructions"])
        tooled = live.build_payload("gpt-live-1.1", "bossa", CONTENT, OFFER, delegate="gpt-5.6-terra")
        delegation = tooled["session"]["delegation"]
        self.assertEqual(delegation["type"], "responses")
        self.assertEqual(delegation["responses"]["model"], "gpt-5.6-terra")
        self.assertEqual([tool["name"] for tool in delegation["responses"]["tools"]], ["record_info", "suggest_whatsapp"])
        self.assertNotIn("NÃO HÁ FERRAMENTAS", tooled["session"]["instructions"])
        self.assertIn("record_info", tooled["session"]["instructions"])

    def test_tools_are_off_unless_enabled_and_model_is_validated(self):
        self.assertIsNone(live.delegate_model({}))
        self.assertEqual(live.delegate_model({"GF_LIVE_TOOLS": "1"}), "gpt-5.6-terra")
        self.assertEqual(live.delegate_model({"GF_LIVE_TOOLS": "1", "GF_LIVE_DELEGATE_MODEL": "gpt-x-1"}), "gpt-x-1")
        with self.assertRaises(ValueError):
            live.delegate_model({"GF_LIVE_TOOLS": "1", "GF_LIVE_DELEGATE_MODEL": "bad model!"})


class ToolExecutionTests(unittest.TestCase):
    def test_finished_function_call_is_answered_and_other_events_are_ignored(self):
        calls = []
        replies = live.tool_replies(FUNCTION_CALL, lambda name, args: calls.append((name, args)) or {"ok": True})
        self.assertEqual(calls[0][0], "record_info")
        self.assertEqual(calls[0][1]["field"], "difficulty")
        self.assertEqual(replies[0]["item"]["type"], "function_call_output")
        self.assertEqual(replies[0]["item"]["call_id"], "call_1")
        self.assertEqual(len(replies), 1)  # response.create is sent once, after every pending call is answered
        self.assertEqual(live.tool_replies({"type": "session.usage.updated"}, lambda *a: {}), [])

    def test_unknown_tool_and_bad_arguments_never_reach_the_database(self):
        runner = live.tool_runner("db", {"id": 1, "role": "manager"}, 5)
        self.assertFalse(runner("delete_everything", {})["ok"])
        self.assertFalse(runner("record_info", {"field": "salary", "value": "x" * 5})["ok"])
        self.assertFalse(runner("record_info", {"field": "company", "value": ""})["ok"])
        self.assertFalse(runner("record_info", None)["ok"])

    def test_temperature_follows_how_much_the_lead_has_told(self):
        from backend.commercial import temperature
        self.assertEqual([temperature(n) for n in (0, 2, 3, 5, 6, 8)],
                         ["frio", "frio", "morno", "morno", "quente", "quente"])

    def test_each_fact_is_stored_once_per_field_and_the_server_decides_the_temperature(self):
        import tempfile
        from pathlib import Path
        from backend.team import TeamStore
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sdr.sqlite3"
            store = TeamStore(path)
            lid = store.create("Ana", "Loja Ana", "ana@example.test")
            before, count = dict(store.lead(lid)), len(store.messages(lid))
            store.db.close()
            run = live.tool_runner(path, {"id": 1, "role": "manager"}, lid)
            facts = [("company", "Loja Ana"), ("activity", "Moda feminina"), ("difficulty", "Demora no atendimento")]
            replies = [run("record_info", {"field": f, "value": v}) for f, v in facts]
            repeat = run("record_info", {"field": "company", "value": "Loja Ana Ltda"})
            denied = live.tool_runner(path, {"id": 99, "role": "seller"}, lid)("record_info", {"field": "timing", "value": "este mês"})
            store = TeamStore(path)
            rows = store.db.execute("SELECT field,value FROM gf_lead_info WHERE lead_id=?", (lid,)).fetchall()
            after, messages = dict(store.lead(lid)), store.messages(lid)
            store.db.close()
        self.assertEqual([r["temperature"] for r in replies], ["frio", "frio", "morno"])
        self.assertEqual([r["known"] for r in replies], [1, 2, 3])
        self.assertEqual(repeat["known"], 3)
        self.assertEqual(dict((r["field"], r["value"]) for r in rows)["company"], "Loja Ana Ltda")
        self.assertFalse(denied["ok"])
        self.assertEqual(len(messages), count + 1)  # one note, when the lead turned warm
        self.assertIn("morno", messages[-1]["text"])
        self.assertEqual(after["phase"], before["phase"])


class FakeSocket:
    def __init__(self, events, tail=0):
        self.events, self.sent, self.tail = [json.dumps(e) for e in events], [], tail

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        async def generator():
            for item in self.events:
                yield item
            if self.tail:
                await asyncio.sleep(self.tail)
        return generator()

    async def send(self, data):
        self.sent.append(json.loads(data))


class SidebandTests(unittest.IsolatedAsyncioTestCase):
    async def test_replays_are_deduplicated_and_results_go_back_on_the_same_socket(self):
        socket, seen = FakeSocket([FUNCTION_CALL, FUNCTION_CALL, {"type": "session.usage.updated"}, COMPLETED]), []

        def connect(url, **kwargs):
            seen.append((url, kwargs))
            return socket
        ran = []
        await live.sideband("sess_abc-1", "sk-test-key", lambda n, a: ran.append(n) or {"ok": True}, connect)
        self.assertEqual(ran, ["record_info"])
        self.assertEqual([m["type"] for m in socket.sent], ["response.item.create", "response.create"])
        self.assertEqual(seen[0][0], "wss://api.openai.com/v1/live/sessions/sess_abc-1/attach")
        self.assertEqual(seen[0][1]["additional_headers"], {"Authorization": "Bearer sk-test-key"})

    async def test_session_id_from_the_provider_is_validated_before_building_the_url(self):
        with self.assertRaises(ValueError):
            await live.sideband("../../evil?x=", "k", lambda n, a: {}, lambda *a, **k: FakeSocket([]))


class ToolRouteTests(unittest.TestCase):
    def setUp(self):
        live._ACTIVE.clear()
        self.app, self.seen, self.sidebands = FastAPI(), [], []
        live.install(self.app, lambda: DBPATH, lambda: "tok", mock_client(seen=self.seen))
        self.client = TestClient(self.app)
        self.env = {"GF_VOICE_OPENAI_API_KEY": "sk-test-secret-key-0000000000", "GF_LIVE_TOOLS": "1"}
        for target, value in (("snapshot", {"id": 7, "role": "manager", "version_id": 1, "content": CONTENT}),):
            patcher = patch.object(live, target, return_value=value)
            self.addCleanup(patcher.stop)
            patcher.start()
        for patcher in (patch.object(live, "environment", lambda: self.env),
                        patch.object(live, "check_lead", lambda *a: None),
                        patch.object(live, "start_sideband", lambda *a: self.sidebands.append(a))):
            self.addCleanup(patcher.stop)
            patcher.start()

    def post(self, **extra):
        return self.client.post("/api/voice-live/session", json={"sdp": OFFER, **extra}, headers=ORIGIN)

    def test_delegation_is_sent_only_with_the_flag_and_a_selected_contact(self):
        self.assertEqual(self.post().status_code, 200)
        self.assertNotIn("delegation", json.loads(self.seen[-1].content)["session"])
        live._ACTIVE.clear()
        self.assertEqual(self.post(lead_id=5).status_code, 200)
        self.assertIn("delegation", json.loads(self.seen[-1].content)["session"])
        self.assertEqual(len(self.sidebands), 1)
        live._ACTIVE.clear()
        self.env.pop("GF_LIVE_TOOLS")
        self.post(lead_id=5)
        self.assertNotIn("delegation", json.loads(self.seen[-1].content)["session"])
        self.assertEqual(len(self.sidebands), 1)


class ConversationRecordTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from backend.team import TeamStore
        live._ACTIVE.clear()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sdr.sqlite3"
        store = TeamStore(self.path)
        self.lid = store.create("Ana", "Loja Ana", "ana@example.test")
        store.db.close()
        self.user = {"id": 1, "role": "manager", "version_id": 1, "content": CONTENT}
        self.app = FastAPI()
        live.install(self.app, lambda: self.path, lambda: "tok", mock_client())
        self.client = TestClient(self.app)
        for patcher in (patch.object(live, "snapshot", side_effect=lambda *a, **k: self.user),
                        patch.object(live, "environment", lambda: {"GF_VOICE_OPENAI_API_KEY": "sk-test-secret-key-0000000000"})):
            self.addCleanup(patcher.stop)
            patcher.start()

    def rows(self):
        from backend.team import TeamStore
        store = TeamStore(self.path)
        try:
            return [dict(r) for r in store.db.execute("SELECT * FROM gf_voice_sessions")]
        finally:
            store.db.close()

    def start(self, **extra):
        return self.client.post("/api/voice-live/session", json={"sdp": OFFER, **extra}, headers=ORIGIN)

    def test_stop_records_one_conversation_with_its_duration_and_contact(self):
        cid = self.start(lead_id=self.lid).json()["cid"]
        live._ACTIVE["wall"] -= 42  # pretend the conversation lasted 42 s
        self.client.post("/api/voice-live/stop", json={"cid": cid}, headers=ORIGIN)
        self.client.post("/api/voice-live/stop", json={"cid": cid}, headers=ORIGIN)  # a repeated stop adds nothing
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["cid"], rows[0]["lead_id"]), (cid, self.lid))
        self.assertTrue(42 <= rows[0]["seconds"] < 50)

    def test_a_foreign_stop_records_nothing_and_a_foreign_contact_is_refused(self):
        self.start()
        self.client.post("/api/voice-live/stop", json={"cid": "0" * 12}, headers=ORIGIN)
        self.assertEqual(self.rows(), [])
        live._ACTIVE.clear()
        self.user = {"id": 99, "role": "seller", "version_id": 1, "content": CONTENT}
        self.assertEqual(self.start(lead_id=self.lid).status_code, 403)

    def test_stats_count_conversations_and_qualified_contacts_by_temperature(self):
        from backend.team import TeamStore
        store = TeamStore(self.path)
        hot, cold, none = self.lid, store.create("Bia", "Loja Bia", "bia@example.test"), store.create("Caio", "Loja Caio", "c@example.test")
        for field in ("company", "activity", "difficulty", "process", "interest", "decision_role"):
            store.record_info(hot, field, "valor")
        store.record_info(cold, "company", "valor")
        for cid, lead, seconds in (("a" * 12, hot, 120), ("b" * 12, hot, 20), ("c" * 12, cold, 45), ("d" * 12, None, 5), ("e" * 12, none, 90)):
            store.record_conversation(cid, 1, lead, seconds)
        stats = store.luiza_stats()[7]
        store.db.close()
        self.assertEqual((stats["conversations"], stats["over_30s"], stats["seconds_total"], stats["seconds_avg"]), (5, 3, 280, 56))
        self.assertEqual(stats["contacts"], 3)  # distinct contacts that talked to Luiza
        self.assertEqual(stats["qualified"], 2)  # any contact that told us something; "none" told nothing
        self.assertEqual(stats["temperatures"], {"frio": 1, "morno": 0, "quente": 1})


class RealEnvironmentTests(unittest.TestCase):
    def test_live_settings_come_from_the_process_environment_not_only_voice_variables(self):
        """environment() only forwards GF_VOICE_*; GF_LIVE_* must still reach the route."""
        import os
        live._ACTIVE.clear()
        app, seen, sidebands = FastAPI(), [], []
        live.install(app, lambda: DBPATH, lambda: "tok", mock_client(seen=seen))
        variables = {"GF_VOICE_OPENAI_API_KEY": "sk-test-secret-key-0000000000", "GF_LIVE_TOOLS": "1",
                     "GF_LIVE_VOICE": "marin", "GF_LIVE_DELEGATE_MODEL": "gpt-x-1"}
        with patch.dict(os.environ, variables), \
                patch.object(live, "snapshot", return_value={"id": 7, "role": "manager", "version_id": 1, "content": CONTENT}), \
                patch.object(live, "check_lead", lambda *a: None), \
                patch.object(live, "start_sideband", lambda *a: sidebands.append(a)):
            response = TestClient(app).post("/api/voice-live/session", json={"sdp": OFFER, "lead_id": 3}, headers=ORIGIN)
        session = json.loads(seen[-1].content)["session"]
        self.assertEqual(response.status_code, 200)
        self.assertEqual(session["audio"]["output"]["voice"], "marin")
        self.assertEqual(session["delegation"]["responses"]["model"], "gpt-x-1")
        self.assertEqual(len(sidebands), 1)


class ToolsFlagAndLogTests(unittest.TestCase):
    def test_session_answer_tells_the_browser_whether_the_server_runs_the_tools(self):
        live._ACTIVE.clear()
        app, sidebands = FastAPI(), []
        live.install(app, lambda: DBPATH, lambda: "tok", mock_client())
        client = TestClient(app)
        with patch.object(live, "snapshot", return_value={"id": 7, "role": "manager", "version_id": 1, "content": CONTENT}), \
                patch.object(live, "environment", lambda: {"GF_VOICE_OPENAI_API_KEY": "sk-test-secret-key-0000000000", "GF_LIVE_TOOLS": "1"}), \
                patch.object(live, "check_lead", lambda *a: None), \
                patch.object(live, "start_sideband", lambda *a: sidebands.append(a)):
            plain = client.post("/api/voice-live/session", json={"sdp": OFFER}, headers=ORIGIN).json()
            live._ACTIVE.clear()
            tooled = client.post("/api/voice-live/session", json={"sdp": OFFER, "lead_id": 3}, headers=ORIGIN).json()
        self.assertIs(plain["tools"], False)
        self.assertIs(tooled["tools"], True)


class SidebandLogTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_event_type_is_logged_once_and_the_inner_type_of_envelopes_is_kept(self):
        envelope = {"type": "response.event", "event_id": "e1", "event": {"type": "response.output_item.added", "item": {"type": "function_call"}}}
        events = [{"type": "session.output_audio.delta", "event_id": f"a{n}"} for n in range(50)] + [envelope]
        with self.assertLogs(live.AUDIO_LOG, "INFO") as logs:
            await live.sideband("sess_1", "k", lambda n, a: {}, lambda *a, **k: FakeSocket(events))
        lines = [line for line in logs.output if "sideband type=" in line]
        self.assertEqual(len(lines), 2)
        self.assertTrue(any("response.event>response.output_item.added" in line for line in lines))


class ParallelToolCallTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def call(call_id, event_id, field):
        return {"type": "response.event", "event_id": event_id, "event": {"type": "response.output_item.done", "item": {
            "type": "function_call", "call_id": call_id, "name": "record_info",
            "arguments": json.dumps({"field": field, "value": "valor"})}}}

    async def test_parallel_calls_get_all_outputs_and_a_single_response_create(self):
        socket = FakeSocket([self.call("c1", "e1", "company"), self.call("c2", "e2", "interest"), COMPLETED])
        await live.sideband("sess_1", "k", lambda n, a: {"ok": True}, lambda *a, **k: socket)
        self.assertEqual([m["type"] for m in socket.sent], ["response.item.create", "response.item.create", "response.create"])
        self.assertEqual([m["item"]["call_id"] for m in socket.sent[:2]], ["c1", "c2"])

    async def test_outputs_are_still_sent_when_no_completion_event_arrives(self):
        socket = FakeSocket([self.call("c1", "e1", "company")], tail=0.4)
        await live.sideband("sess_1", "k", lambda n, a: {"ok": True}, lambda *a, **k: socket, settle=0.05)
        self.assertEqual([m["type"] for m in socket.sent], ["response.item.create", "response.create"])

    async def test_provider_errors_are_logged_with_type_and_code_but_not_the_key(self):
        error = {"type": "error", "event_id": "x1", "error": {"type": "invalid_request_error", "code": "tool_outputs_required",
                                                             "message": "Bearer sk-abcdefghijklmnop12345 missing outputs"}}
        with self.assertLogs(live.AUDIO_LOG, "WARNING") as logs:
            await live.sideband("sess_1", "k", lambda n, a: {}, lambda *a, **k: FakeSocket([error]))
        line = "\n".join(logs.output)
        self.assertIn("tool_outputs_required", line)
        self.assertIn("invalid_request_error", line)
        self.assertNotIn("sk-abcdefghijklmnop12345", line)


class RecentConversationsTests(unittest.TestCase):
    def test_recent_conversations_list_contact_duration_and_temperature_newest_first(self):
        import tempfile
        from pathlib import Path
        from backend.team import TeamStore
        with tempfile.TemporaryDirectory() as folder:
            store = TeamStore(Path(folder) / "sdr.sqlite3")
            hot, quiet = store.create("Ana", "Loja Ana", "ana@example.test"), store.create("Bia", "", "bia@example.test")
            for field in ("company", "activity", "difficulty", "process", "interest", "decision_role"):
                store.record_info(hot, field, "valor")
            store.record_conversation("a" * 12, 1, hot, 120)
            store.record_conversation("b" * 12, 1, quiet, 30)
            store.record_conversation("c" * 12, 1, None, 5)
            rows = store.luiza_recent()
            store.db.close()
        self.assertEqual([r["cid"][0] for r in rows], ["c", "b", "a"])
        self.assertEqual((rows[2]["name"], rows[2]["company"], rows[2]["seconds"]), ("Ana", "Loja Ana", 120))
        self.assertEqual((rows[2]["known"], rows[2]["temperature"]), (6, "quente"))
        self.assertEqual((rows[1]["known"], rows[1]["temperature"]), (0, ""))  # talked, but told us nothing yet
        self.assertEqual((rows[0]["lead_id"], rows[0]["name"]), (None, ""))

    def test_lead_temperatures_only_include_contacts_that_told_us_something(self):
        import tempfile
        from pathlib import Path
        from backend.team import TeamStore
        with tempfile.TemporaryDirectory() as folder:
            store = TeamStore(Path(folder) / "sdr.sqlite3")
            warm, quiet, other = (store.create(n, "", n + "@example.test") for n in ("Ana", "Bia", "Caio"))
            for field in ("company", "activity", "difficulty"):
                store.record_info(warm, field, "valor")
            store.record_info(other, "company", "valor")
            result = store.lead_temperatures({warm, quiet})  # "other" is outside the caller's portfolio
            store.db.close()
        self.assertEqual(result, {warm: "morno"})


class WhatsAppSuggestionTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from backend import whatsapp
        from backend.team import TeamStore
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sdr.sqlite3"
        store = TeamStore(self.path)
        whatsapp.schema(store)
        self.lid = store.create("Ana", "Loja Ana", "ana@example.test")
        self.blocked = store.create("Bia", "Loja Bia", "bia@example.test")
        store.update(self.blocked, blocked=1)
        store.db.close()
        self.manager = {"id": 1, "role": "manager"}

    def notes_and_sends(self):
        from backend.team import TeamStore
        store = TeamStore(self.path)
        try:
            notes = [m["text"] for m in store.messages(self.lid) if m["provider"] == "Luiza · sugestão de WhatsApp"]
            return notes, store.db.execute("SELECT count(*) FROM wa_sends").fetchone()[0]
        finally:
            store.db.close()

    def test_suggestion_needs_the_contact_consent_and_never_sends(self):
        run = live.tool_runner(self.path, self.manager, self.lid)
        refused = run("suggest_whatsapp", {"category": "confirmation", "consent": False})
        self.assertFalse(refused["ok"])
        self.assertEqual(self.notes_and_sends(), ([], 0))
        accepted = run("suggest_whatsapp", {"category": "scheduling", "consent": True})
        notes, sends = self.notes_and_sends()
        self.assertTrue(accepted["ok"])
        self.assertEqual(len(notes), 1)
        self.assertIn("WhatsApp", notes[0])
        self.assertEqual(sends, 0)  # a seller confirms the real send on the WhatsApp page

    def test_blocked_contacts_unknown_categories_and_foreign_sellers_are_refused(self):
        args = {"category": "confirmation", "consent": True}
        self.assertFalse(live.tool_runner(self.path, self.manager, self.blocked)("suggest_whatsapp", args)["ok"])
        self.assertFalse(live.tool_runner(self.path, self.manager, self.lid)("suggest_whatsapp", {"category": "promo", "consent": True})["ok"])
        self.assertFalse(live.tool_runner(self.path, {"id": 99, "role": "seller"}, self.lid)("suggest_whatsapp", args)["ok"])
        self.assertEqual(self.notes_and_sends(), ([], 0))
