"""Scripted conversation effects; not a claim about live model speech quality."""
import json
from pathlib import Path
from unittest.mock import patch

from backend.voice.tools import AgentTools
from backend.voice import policy
from backend.connectors import GoogleCalendar
from backend.tests.test_voice import VoiceFixture, NOW

SCENARIOS = json.loads((Path(__file__).parents[1] / "voice/scenarios.json").read_text())


class ConversationScenarios(VoiceFixture):
    def execute_scenario(self, scenario):
        call = self.start_call()
        cid, effect = call["id"], scenario["effect"]
        tools = AgentTools(self.repo, cid)
        if scenario.get("provider"):
            if scenario.get("answered_by"):
                with self.repo.db:self.repo.db.execute("UPDATE voice_calls SET answered_by=? WHERE id=?", (scenario["answered_by"],cid))
            self.repo.apply_event(cid,"event",scenario["provider"],{},3,NOW)
            self.assertEqual(self.repo.db.execute("SELECT status FROM voice_tasks WHERE id=?",(call["task_id"],)).fetchone()[0],"queued")
            self.assertEqual(self.repo.call(cid)["classification"],"human_review")
            return
        self.say(cid,"utterance",scenario["utterance"])
        if effect=="qualified_suggestion":
            for field,value in (("difficulty","clientes"),("interest","advance"),("decision_role","decision_maker")):
                result=tools.run("record_evidence",{"field":field,"value":value,"certainty":"confirmed","quote":scenario["utterance"],"item_id":"utterance"},field)
                self.assertTrue(result["ok"])
            result=tools.run("record_result",{"classification":"qualified","summary":scenario["utterance"],"next_action":"seller_review"},"result")
            self.assertEqual(result["classification"],"qualified")
            self.assertEqual(self.repo.base.stage(self.repo.base.lead(self.lid)),"new")
        elif effect=="no_interest":
            tools.run("record_evidence",{"field":"interest","value":"no","certainty":"confirmed","quote":scenario["utterance"],"item_id":"utterance"},"interest")
            result=tools.run("record_result",{"classification":"no_interest","summary":scenario["utterance"],"next_action":"no_interest"},"result")
            self.assertEqual(result["classification"],"no_interest")
            self.assertFalse(self.repo.base.lead(self.lid)["blocked"])
            self.repo.apply_event(cid,"end","completed",{},3,self.clock[0])
            self.assertEqual(self.repo.db.execute("SELECT status FROM voice_tasks WHERE id=?",(call["task_id"],)).fetchone()[0],"done")
        elif effect=="do_not_contact":
            result=tools.run("do_not_contact",{"item_id":"utterance","quote":scenario["utterance"]},"stop")
            self.assertTrue(result["blocked"])
        elif effect in ("wrong_person","poor_audio"):
            result=tools.run("end_conversation",{"reason":effect},"end")
            self.assertTrue(result["end_call"])
            self.assertEqual(self.repo.call(cid)["next_action"],"human_review")
        elif effect=="clarify_time":
            result=tools.run("prepare_callback",{"at":scenario["utterance"]},"callback")
            self.assertFalse(result["ok"])
            self.assertIsNone(self.repo.call(cid)["callback_at"])
        elif effect=="calendar_conflict":
            # No validated offer: a model cannot turn a desired time into a reservation.
            result=tools.run("book_meeting",{"offer_id":"unavailable","start":"2030-11-05T10:00:00-03:00","item_id":"utterance","quote":scenario["utterance"]},"book")
            self.assertFalse(result["ok"])
            self.assertEqual(self.repo.db.execute("SELECT count(*) FROM meetings").fetchone()[0],0)
        else:
            result=tools.run("human_review",{"reason":scenario["utterance"]},"human")
            self.assertTrue(result["seller_review"])
            self.assertFalse(result["live_transfer"])
            self.assertEqual(self.repo.call(cid)["classification"],"human_review")


def scenario_test(value):
    def test(self):
        self.execute_scenario(value)
    return test


for entry in SCENARIOS:
    setattr(ConversationScenarios, "test_scenario_" + entry["id"], scenario_test(entry))
