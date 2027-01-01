import base64
import json
import os
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from intelligence.storage import *
from intelligence.research import *
from intelligence.web import handle

DAY=20819
def row(n,p="6♠2♦",b="4♥3♣9♠",day=DAY,**kw):
    return dict(number=n,stamp=day*86400+(n-1)*60+5,uid=f"g{day}-{n}",player=p,banker=b,**kw)

class Lab(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/"test.sqlite3";self.db=connect(self.path)
    def tearDown(self):
        self.db.close();self.temp.cleanup()
    def test_duplicates_gaps_rollover(self):
        for r in (row(1439),row(1,day=DAY+1),row(2,day=DAY+1)):
            self.assertEqual(ingest(self.db,r),"ok")
        self.assertEqual(ingest(self.db,row(1439)),"duplicate")
        self.assertEqual(audit(self.db)["missing"],1)
        self.assertEqual(ingest(self.db,row(1440),source="telegram"),"ok")
        self.assertEqual(audit(self.db)["missing"],0)
        self.assertEqual(audit(self.db)["reviews"]["late_final"],1)
    def test_pending_and_corrected(self):
        bad=row(1,p="6♠",final=False)
        self.assertNotEqual(ingest(self.db,bad),"ok")
        self.assertEqual(ingest(self.db,row(1)),"ok")
        new=row(1,p="A♠2♦")
        self.assertEqual(ingest(self.db,new),"correction_needs_review")
        self.assertEqual(ingest(self.db,new,allow_correction=True),"corrected")
        self.assertEqual(audit(self.db)["revisions"],1)
        self.assertEqual(len(rows(self.db)),1)
    def test_parse_final(self):
        t="#N856 0 (J♦️Q♣️K♠️) - ✅4 (6♥️8♠️) #П2 #T4 (ID: 783378906)"
        self.assertEqual(parse_channel(t,DAY*86400+855*60)["scores"],[0,4])
        with self.assertRaises(ValueError):parse_channel(t.replace("✅",""),DAY*86400)
    def test_features(self):
        r=row(1,p="6♠6♦",b="A♥A♥")
        f=describe(r,True)
        self.assertIn("six:player:multiple",f)
        self.assertIn("player:repeat:6",f)
        self.assertIn("winner:draw",f)
        self.assertIn("player:suit:♠",f);self.assertIn("player:suit:♦",f)
        self.assertNotIn("player:suit:♣",f)
        self.assertIn("player:handicap:+1.5",f)
        self.assertNotIn("player:handicap:-1.5",f)
    def test_royal_exact(self):
        for n in (1,5,7,8,9):
            ingest(self.db,row(n,p="J♠Q♠K♥" if n==1 else "2♣3♦",b="5♥6♦"))
        data=baseline(rows(self.db),True)
        j=next(x for x in data if x["name"]=="ROYAL J")
        self.assertEqual(j["missing"],1);self.assertEqual(j["settled"],0)
    def test_immutable_live_plan_and_replay(self):
        # Clock matches the source schedule while target is future.
        key=DAY*1440
        cfg=dict(trigger="player:rank:6",target="player:suit:♦",offset=2,depth=2000,version=1)
        self.db.execute("INSERT INTO frozen(config,boundary,horizon,baseline,created) VALUES(?,?,?,?,?)",(json.dumps(cfg),key-1,500,.5,DAY*86400))
        with patch("intelligence.research.time.time",return_value=DAY*86400+5):
            ingest(self.db,row(1),source="telegram");live_event(self.db,key)
        self.assertEqual(self.db.execute("SELECT target FROM plans").fetchone()[0],key+2)
        with patch("intelligence.research.time.time",return_value=DAY*86400+125):
            ingest(self.db,row(3),source="telegram");live_event(self.db,key+2);live_event(self.db,key+2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM observations").fetchone()[0],1)
        self.db.commit();self.db.close();self.db=connect(self.path)
        self.assertEqual(self.db.execute("SELECT count(*) FROM observations").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT hit FROM observations").fetchone()[0],1)
        ingest(self.db,row(3,p="A♠2♥"),source="telegram",allow_correction=True)
        validate(self.db,rows(self.db))
        self.assertEqual(self.db.execute("SELECT hit FROM observations").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT target FROM plans ORDER BY trigger").fetchone()[0],key+2)
    def test_web_closed(self):
        put(self.db,"report",{});self.db.commit()
        with patch.dict(os.environ,{"INTELLIGENCE_WEB_PASSWORD":""}):
            self.assertEqual(handle("/","",self.path)[0],401)
            self.assertEqual(handle("/health","",self.path)[0],200)
        with patch.dict(os.environ,{"INTELLIGENCE_WEB_PASSWORD":"testpassword12","INTELLIGENCE_WEB_USER":"admin"}):
            token=base64.b64encode(b"admin:testpassword12").decode()
            self.assertEqual(handle("/","Basic "+token,self.path)[0],200)
            self.assertEqual(handle("/api/report","",self.path)[0],401)
    def test_not_enough_history(self):
        for n in range(1,20):ingest(self.db,row(n))
        h=rows(self.db)
        self.assertEqual(freeze(self.db,screen(h),h),0)
    def test_null_gate_and_rotation(self):
        h=[dict(seq=i) for i in range(10000)]
        bad={"tested":1000000,"top":[dict(trigger="player:rank:A",target="banker:suit:♣",offset=5,depth=1000,z=2.5,n=200,rate=.6,baseline=.5)]}
        self.assertEqual(freeze(self.db,bad,h),0)
    def test_price_never_substituted(self):
        from intelligence.web import page
        self.assertIn("Финансовая оценка недоступна",page({}))

if __name__=="__main__":unittest.main()
