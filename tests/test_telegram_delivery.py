import os
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from intelligence.storage import connect, ingest, meta
from intelligence.notifications import setup,deliver,settle,message

class Delivery(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"test.sqlite3"
        self.db=connect(self.path)
        self.now=2000000000
        self.target=self.now//60+5
        self.chat=-100123
    def tearDown(self):
        self.db.close();self.temp.cleanup()
    def plan(self,target=None,cohort="validation",feature="player:suit:♦",created=None):
        target=self.target if target is None else target
        created=self.now if created is None else created
        cfg=json.dumps(dict(trigger="private-rule-do-not-expose",target=feature,offset=15,depth=2000))
        c=self.db.execute("INSERT INTO frozen(config,boundary,horizon,baseline,created,status) VALUES(?,?,?,?,?,?)",(cfg+(" " if cohort=="confirmed" else ""),target-20,500,.4,created,cohort)).lastrowid
        self.db.execute("INSERT INTO plans(candidate,trigger,target,created,cohort) VALUES(?,?,?,?,?)",(c,target-15,target,created,cohort)); self.db.commit()
        return c
    def event(self,target,p="2♦3♠"):
        number=target%1440+1
        self.assertEqual(ingest(self.db,dict(number=number,stamp=target*60,uid="x"+str(target),player=p,banker="4♥3♣"),source="telegram"),"ok")
        self.db.commit()
    def test_same_channel_alias_blocked(self):
        with patch("intelligence.notifications.api",return_value={"id":self.chat,"type":"channel"}):
            self.assertIsNone(setup(self.db,"test-token","@source",str(self.chat)))
        self.assertEqual(meta(self.db,"forecast_status"),"same_channel")
    def test_no_output_without_config(self):
        with patch("intelligence.notifications.api") as api:
            self.assertIsNone(setup(self.db,"test-token","-100999",""))
            api.assert_not_called()
    def test_send_once_and_exact_result(self):
        self.plan()
        with patch("intelligence.notifications.time.time",return_value=self.now),patch("intelligence.notifications.api",return_value={"message_id":51}) as api:
            deliver(self.db,"fake",self.chat)
            deliver(self.db,"fake",self.chat)
            self.assertEqual(api.call_count,1)
            self.assertEqual(api.call_args.args[1],"sendMessage")
            self.assertIn("масть ♦",api.call_args.kwargs["text"])
            self.assertNotIn("private-rule",api.call_args.kwargs["text"])
            self.assertEqual(api.call_args.kwargs["chat_id"],self.chat)
        self.db.close();self.db=connect(self.path)
        self.event(self.target-1)
        with patch("intelligence.notifications.api",return_value=True) as api:
            settle(self.db,"fake",self.chat);api.assert_not_called()
            self.event(self.target)
            settle(self.db,"fake",self.chat);settle(self.db,"fake",self.chat)
            self.assertEqual(api.call_count,1)
            self.assertEqual(api.call_args.args[1],"editMessageText")
            self.assertEqual(api.call_args.kwargs["message_id"],51)
            self.assertIn("совпало",api.call_args.kwargs["text"])
    def test_no_duplicate_across_candidates_and_restarts(self):
        self.plan();confirmed=self.plan(cohort="confirmed")
        with patch("intelligence.notifications.time.time",return_value=self.now),patch("intelligence.notifications.api",return_value={"message_id":1}) as api:
            deliver(self.db,"fake",self.chat);deliver(self.db,"fake",self.chat)
            self.assertEqual(api.call_count,1)
            self.assertEqual(self.db.execute("SELECT candidate FROM telegram_outbox").fetchone()[0],confirmed)
    def test_expired_and_already_known_not_sent(self):
        self.plan(target=self.now//60-1,created=self.now-300)
        self.event(self.target)
        self.plan(cohort="confirmed")
        with patch("intelligence.notifications.time.time",return_value=self.now),patch("intelligence.notifications.api") as api:
            deliver(self.db,"fake",self.chat);api.assert_not_called()
    def test_ambiguous_request_never_retried(self):
        self.plan()
        with patch("intelligence.notifications.time.time",return_value=self.now),patch("intelligence.notifications.api",side_effect=TimeoutError) as api:
            deliver(self.db,"fake",self.chat);deliver(self.db,"fake",self.chat)
            self.assertEqual(api.call_count,1)
        self.assertEqual(self.db.execute("SELECT state FROM telegram_outbox").fetchone()[0],"uncertain")
    def test_gap_then_exact_final(self):
        self.plan()
        with patch("intelligence.notifications.time.time",return_value=self.now),patch("intelligence.notifications.api",return_value={"message_id":51}):
            deliver(self.db,"fake",self.chat)
        self.event(self.target+1)
        with patch("intelligence.notifications.api",return_value=True) as api:
            settle(self.db,"fake",self.chat)
            self.assertIn("отсутствует",api.call_args.kwargs["text"])
            self.event(self.target,p="2♠3♣")
            settle(self.db,"fake",self.chat)
            self.assertIn("не совпало",api.call_args.kwargs["text"])
    def test_wrong_destination_never_used_for_old_message(self):
        self.plan()
        with patch("intelligence.notifications.time.time",return_value=self.now),patch("intelligence.notifications.api",return_value={"message_id":51}):
            deliver(self.db,"fake",self.chat)
        self.event(self.target)
        with patch("intelligence.notifications.api") as api:
            settle(self.db,"fake",-100000);api.assert_not_called()

if __name__=="__main__":unittest.main()
