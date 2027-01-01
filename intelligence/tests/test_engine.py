import sqlite3
import unittest
from intelligence.engine import initialize,ingest,report,parse_hand,candidates,normalize

class LabTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        initialize(self.db)

    def tearDown(self):
        self.db.close()

    def row(self,seq,p="6♠K♣",b="2♥3♦K♠"):
        return dict(seq=seq,game_day="2027-01-01",number=seq,
                    source_id="game-"+str(seq),settled_at=seq*60,
                    player=p,banker=b)

    def test_six_and_duplicate(self):
        for seq in range(1,4):
            self.assertEqual(ingest(self.db,self.row(seq)), "ok")
        self.assertEqual(ingest(self.db,self.row(3)),"duplicate")

    def test_missing_target_never_shifts(self):
        for seq in (1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,18,19):
            ingest(self.db,self.row(seq,p="6♠K♣",b="2♥3♦K♠"))
        signals=self.db.execute("SELECT target_seq,state FROM signals WHERE target_seq=17").fetchall()
        self.assertTrue(all(state=="gap" for _,state in signals))

    def test_royal_pick(self):
        g=normalize(self.row(1,p="J♠2♦3♥",b="2♥3♦"))
        self.assertIn(("ROYAL J","♣",5),candidates(g))

    def test_correction_quarantined(self):
        ingest(self.db,self.row(1))
        x=self.row(1,p="6♦K♣")
        self.assertEqual(ingest(self.db,x),"correction_needs_review")

    def test_reject_incomplete(self):
        with self.assertRaises(ValueError):
            parse_hand("6♠")

if __name__=="__main__":
    unittest.main()
