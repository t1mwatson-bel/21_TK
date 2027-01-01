"""Deterministic, forward-only baccarat experiment engine. No network or betting."""
import json
import re
import sqlite3
from pathlib import Path

SUITS = "♠♣♦♥"
RANKS = {str(n): n for n in range(2, 10)} | {"A":1,"10":0,"J":0,"Q":0,"K":0}
MIRROR = {"♠":"♦", "♦":"♠", "♣":"♥", "♥":"♣"}
CARD = re.compile(r"(10|[2-9AJQKA])([♠♣♦♥])")
SCHEMA = """
CREATE TABLE IF NOT EXISTS rounds (
 seq INTEGER PRIMARY KEY, game_day TEXT NOT NULL, number INTEGER NOT NULL,
 source_id TEXT NOT NULL UNIQUE, settled_at INTEGER NOT NULL,
 player TEXT NOT NULL, banker TEXT NOT NULL,
 player_score INTEGER NOT NULL, banker_score INTEGER NOT NULL,
 winner TEXT NOT NULL, initial_batch INTEGER NOT NULL DEFAULT 0,
 UNIQUE(game_day,number));
CREATE TABLE IF NOT EXISTS signals (
 source_seq INTEGER NOT NULL, strategy TEXT NOT NULL, suit TEXT NOT NULL,
 target_seq INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
 hit INTEGER, version TEXT NOT NULL DEFAULT 'v1',
 PRIMARY KEY(source_seq,strategy,version));
CREATE INDEX IF NOT EXISTS signals_due ON signals(target_seq,state);
CREATE TABLE IF NOT EXISTS audit (reason TEXT PRIMARY KEY, total INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def parse_hand(value):
    if not isinstance(value, str):
        raise ValueError("hand must be string")
    raw=value.replace("️","").replace(" ","")
    cards=CARD.findall(raw)
    if len(cards) not in (2,3) or "".join(r+s for r,s in cards)!=raw:
        raise ValueError("invalid or incomplete hand")
    return cards


def score(cards):
    return sum(RANKS[r] for r,_ in cards)%10


def normalize(row):
    p,b=parse_hand(row["player"]),parse_hand(row["banker"])
    day=str(row["game_day"])
    n=int(row["number"])
    if not 1<=n<=1440:
        raise ValueError("invalid game number")
    if not row.get("source_id") or day in ("", "None"):
        raise ValueError("missing source identity")
    ps,bs=score(p),score(b)
    return dict(seq=int(row["seq"]),game_day=day,number=n,
      source_id=str(row["source_id"]),settled_at=int(row["settled_at"]),
      player="".join(r+s for r,s in p), banker="".join(r+s for r,s in b),
      player_score=ps,banker_score=bs,
      winner="tie" if ps==bs else "player" if ps>bs else "banker")


def candidates(round_):
    p,b=parse_hand(round_["player"]),parse_hand(round_["banker"])
    out=[]
    for side,hand in (("SIX PLAYER",p),("SIX DEALER",b)):
        six=[s for r,s in hand if r=="6"]
        if len(six)==1:
            out.append((side,MIRROR[six[0]],15))
    first=p[0][0]
    if first=="Q" and len(p)==len(b)==2:
        out.append(("ROYAL Q","♦",5))
    if first in ("J","K","A") and len(p)==3:
        out.append(("ROYAL "+first,{"J":"♣","K":"♥","A":"♠"}[first],5))
    return out


def anomaly(round_):
    return (len(parse_hand(round_["player"]))==2 and
            len(parse_hand(round_["banker"]))==2) or (round_["winner"]=="tie")


def increment(db,reason):
    db.execute("INSERT INTO audit VALUES(?,1) ON CONFLICT(reason) DO UPDATE SET total=total+1",(reason,))


def ingest(db,row):
    """Require caller-supplied absolute chronological seq. Results never shift missing targets."""
    r=normalize(row)
    existing=db.execute("SELECT source_id,player,banker FROM rounds WHERE seq=?",(r["seq"],)).fetchone()
    other=db.execute("SELECT seq FROM rounds WHERE source_id=?",(r["source_id"],)).fetchone()
    if other and other[0]!=r["seq"]:
        increment(db,"duplicate_source_id")
        return "duplicate_source_id"
    other=db.execute("SELECT seq FROM rounds WHERE game_day=? AND number=?",(r["game_day"],r["number"])).fetchone()
    if other and other[0]!=r["seq"]:
        increment(db,"duplicate_day_number")
        return "duplicate_day_number"
    if existing:
        if existing==(r["source_id"],r["player"],r["banker"]):
            increment(db,"duplicate")
            return "duplicate"
        increment(db,"correction_needs_review")
        return "correction_needs_review"
    prev=db.execute("SELECT seq,settled_at FROM rounds ORDER BY seq DESC LIMIT 1").fetchone()
    if prev and (r["seq"]<=prev[0] or r["settled_at"]<prev[1]):
        increment(db,"late_needs_review")
        return "late_needs_review"
    if prev and r["seq"]>prev[0]+1:
        increment(db,"missing_rounds")
    with db:
        db.execute("""INSERT INTO rounds(seq,game_day,number,source_id,settled_at,
          player,banker,player_score,banker_score,winner)
          VALUES(:seq,:game_day,:number,:source_id,:settled_at,:player,:banker,
          :player_score,:banker_score,:winner)""",r)
        # Settle only exact target; a missing game is not a replacement.
        for source,strategy,suit in db.execute("""SELECT source_seq,strategy,suit FROM signals
          WHERE target_seq=? AND state='pending'""",(r["seq"],)).fetchall():
            hit=int(suit in {s for _,s in parse_hand(r["player"])})
            db.execute("UPDATE signals SET hit=?,state='settled' WHERE source_seq=? AND strategy=?",
                       (hit,source,strategy))
        db.execute("UPDATE signals SET state='gap' WHERE state='pending' AND target_seq<?",(r["seq"],))
        # Finalize previous trigger only after right neighbor arrives, with no gaps.
        if prev and prev[0]==r["seq"]-1:
            source=prev[0]
            trigger=db.execute("SELECT * FROM rounds WHERE seq=?",(source,)).fetchone()
            columns=[d[0] for d in db.execute("SELECT * FROM rounds LIMIT 0").description]
            t=dict(zip(columns,trigger))
            left=db.execute("SELECT * FROM rounds WHERE seq=?",(source-1,)).fetchone()
            l=dict(zip(columns,left)) if left else None
            for name,suit,offset in candidates(t):
                is_six=name.startswith("SIX")
                # For SIX, reject abnormal adjacent rounds, and also abnormal triggers
                # for SIX PLAYER or dealer-first-of-two.
                if is_six and (l is None or anomaly(l) or anomaly(r)):
                    increment(db,"excluded_neighbor")
                    continue
                if is_six and (name=="SIX PLAYER" or
                   (name=="SIX DEALER" and len(parse_hand(t["banker"]))==2 and
                    parse_hand(t["banker"])[0][0]=="6")) and anomaly(t):
                    increment(db,"excluded_trigger")
                    continue
                target=source+offset
                saved=db.execute("SELECT player FROM rounds WHERE seq=?",(target,)).fetchone()
                if saved:
                    hit=int(suit in {s for _,s in parse_hand(saved[0])})
                    db.execute("INSERT OR IGNORE INTO signals(source_seq,strategy,suit,target_seq,state,hit) VALUES(?,?,?,?,?,?)",(source,name,suit,target,"settled",hit))
                else:
                    db.execute("INSERT OR IGNORE INTO signals(source_seq,strategy,suit,target_seq) VALUES(?,?,?,?)",(source,name,suit,target))
    return "ok"


def close_batch(db):
    """Explicitly close incomplete targets after all available finalized rounds are imported."""
    last=db.execute("SELECT max(seq) FROM rounds").fetchone()[0]
    if last is None:
        return
    with db:
        db.execute("UPDATE signals SET state=? WHERE state=? AND target_seq<=?",("gap","pending",last))


def initialize(db):
    db.executescript(SCHEMA)


def report(db):
    rounds=db.execute("SELECT count(*) FROM rounds").fetchone()[0]
    series=[]
    for name,n,done,wins,gaps in db.execute("""SELECT strategy,count(*),
       sum(state='settled'),sum(CASE WHEN hit=1 THEN 1 ELSE 0 END),sum(state='gap')
       FROM signals GROUP BY strategy ORDER BY strategy"""):
        series.append(dict(strategy=name,signals=n,settled=done or 0,
              d0_wins=wins or 0,d0_rate=round(100*wins/done,2) if done else None,
              gaps=gaps or 0))
    return {"rounds":rounds,"strategies":series,
       "audit":dict(db.execute("SELECT reason,total FROM audit"))}


def run_jsonl(input_path,db_path):
    path=Path(db_path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(path) as db:
        initialize(db)
        for line in Path(input_path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                ingest(db,json.loads(line))
        return report(db)
