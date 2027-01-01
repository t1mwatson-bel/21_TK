"""Finalized event store. No access to existing bot credentials or bank."""
import datetime as dt
import json
import re
import sqlite3
import time
from pathlib import Path

SUITS = "♠♣♦♥"
MIRROR = dict(zip("♠♣♦♥", "♦♥♠♣"))
RANKS = {str(n): n for n in range(2, 10)} | {"A":1,"10":0,"J":0,"Q":0,"K":0}
CARD = re.compile(r"(10|[2-9AJQK])([♠♣♦♥])")
SCHEMA = """
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, uid TEXT UNIQUE NOT NULL,
 day TEXT NOT NULL, number INTEGER NOT NULL, stamp INTEGER NOT NULL, observed INTEGER NOT NULL,
 player TEXT NOT NULL, banker TEXT NOT NULL, source TEXT NOT NULL, raw_r INTEGER,
 revision INTEGER NOT NULL DEFAULT 0, UNIQUE(day,number));
CREATE TABLE IF NOT EXISTS reviews(id INTEGER PRIMARY KEY, seq INTEGER, uid TEXT,
 reason TEXT, payload TEXT NOT NULL, created INTEGER NOT NULL, UNIQUE(reason,payload));
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS frozen(id INTEGER PRIMARY KEY, config TEXT NOT NULL UNIQUE,
 boundary INTEGER NOT NULL, horizon INTEGER NOT NULL, baseline REAL NOT NULL, created INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'validation', reason TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS observations(candidate INTEGER, trigger INTEGER, target INTEGER,
 hit INTEGER, control INTEGER, PRIMARY KEY(candidate,trigger));
CREATE TABLE IF NOT EXISTS plans(candidate INTEGER NOT NULL, trigger INTEGER NOT NULL, target INTEGER NOT NULL,
 control_target INTEGER, created INTEGER NOT NULL, cohort TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
 PRIMARY KEY(candidate,trigger));
CREATE INDEX IF NOT EXISTS plans_due ON plans(target,state);
CREATE TABLE IF NOT EXISTS decisions(target INTEGER PRIMARY KEY, candidate INTEGER,
 reason TEXT NOT NULL, hit INTEGER);
CREATE TABLE IF NOT EXISTS telegram_outbox(target INTEGER PRIMARY KEY, candidate INTEGER NOT NULL,
 trigger INTEGER NOT NULL, feature TEXT NOT NULL, chat_id INTEGER NOT NULL, state TEXT NOT NULL,
 created INTEGER NOT NULL, message_id INTEGER, result TEXT NOT NULL DEFAULT 'pending',
 result_revision INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS telegram_outbox_state ON telegram_outbox(state,chat_id,target);
CREATE TABLE IF NOT EXISTS revision_log(id INTEGER PRIMARY KEY, seq INTEGER, old TEXT, new TEXT, stamp INTEGER);
"""

def connect(path):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(path,timeout=15)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=15000")
    db.executescript(SCHEMA)
    return db

def hand(value):
    raw=re.sub(r"[\s,️]", "",value.upper().replace("А","A"))
    cards=CARD.findall(raw)
    if len(cards) not in (2,3) or "".join(a+b for a,b in cards)!=raw:
        raise ValueError("invalid_hand")
    return cards

def score(cards):
    return sum(RANKS[r] for r,_ in cards)%10

def position(number,stamp):
    if not 1<=number<=1440: raise ValueError("number")
    # 00:00 UTC = 03:00 MSK. Infer nearest scheduled day from message timestamp,
    # never treat it as proven start time or confirmed settlement time.
    day=(stamp-(number-1)*60+43200)//86400
    expected=day*86400+(number-1)*60
    if abs(stamp-expected)>600: raise ValueError("schedule_uncertain")
    return day*1440+number-1,dt.date.fromordinal(dt.date(1970,1,1).toordinal()+day).isoformat()

def winner(p,b):
    return "player" if p>b else "banker" if b>p else "draw"

def meta(db,key,default=None):
    row=db.execute("SELECT value FROM meta WHERE key=?",(key,)).fetchone()
    return json.loads(row[0]) if row else default

def put(db,key,value):
    db.execute("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,json.dumps(value,ensure_ascii=False)))

def review(db,reason,payload,seq=None,uid=None):
    db.execute("INSERT OR IGNORE INTO reviews(seq,uid,reason,payload,created) VALUES(?,?,?,?,?)",
               (seq,uid,reason,json.dumps(payload,ensure_ascii=False,sort_keys=True),int(time.time())))
    return reason

def ingest(db,row,source="archive",allow_correction=False):
    try:
        n,stamp=int(row["number"]),int(row["stamp"])
        uid=str(row["uid"]).strip()
        if not uid or uid=="None": raise ValueError("identity")
        seq,day=position(n,stamp)
        p,b=hand(row["player"]),hand(row["banker"])
        ps,bs=score(p),score(b)
        if row.get("scores") is not None and list(row["scores"])!=[ps,bs]: raise ValueError("score_mismatch")
        if row.get("final") is False: raise ValueError("pending")
        if row.get("raw_r") is not None and bool(row["raw_r"])!=(len(p)==len(b)==2): raise ValueError("tag_mismatch")
        rawp,rawb=("".join(a+s for a,s in cards) for cards in (p,b))
    except (ValueError,TypeError,KeyError,AttributeError) as e:
        return review(db,str(e),row)
    old=db.execute("SELECT * FROM events WHERE seq=? OR uid=?",(seq,uid)).fetchall()
    if old:
        if len(old)!=1 or old[0]["seq"]!=seq or old[0]["uid"]!=uid:
            return review(db,"identity_conflict",row,seq,uid)
        old=old[0]
        if (old["player"],old["banker"])==(rawp,rawb): return "duplicate"
        if not allow_correction: return review(db,"correction_needs_review",row,seq,uid)
        db.execute("INSERT INTO revision_log(seq,old,new,stamp) VALUES(?,?,?,?)",(seq,json.dumps(dict(old),ensure_ascii=False),json.dumps(row,ensure_ascii=False),int(time.time())))
        db.execute("UPDATE events SET player=?,banker=?,raw_r=?,revision=revision+1 WHERE seq=?",(rawp,rawb,row.get("raw_r"),seq))
        # Already frozen decisions are not regenerated; research outcome refresh happens separately.
        put(db,"revision_dirty",True)
        return "corrected"
    end=db.execute("SELECT max(seq) FROM events").fetchone()[0]
    if end is not None and seq<end and source!="archive":
        review(db,"late_final",row,seq,uid)
    db.execute("INSERT INTO events(seq,uid,day,number,stamp,observed,player,banker,source,raw_r) VALUES(?,?,?,?,?,?,?,?,?,?)",
               (seq,uid,day,n,stamp,int(time.time()),rawp,rawb,source,row.get("raw_r")))
    return "ok"

def import_sqlite(db,path):
    path=Path(path).resolve()
    if not path.is_file(): raise FileNotFoundError("source SQLite not present")
    if path == Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve(): raise ValueError("source=destination")
    src=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=5)
    src.row_factory=sqlite3.Row
    try:
        src.execute("BEGIN")
        count=0
        for row in src.execute("SELECT number,uid,stamp,player,banker FROM games ORDER BY seq"):
            result=ingest(db,dict(row))
            count+=result=="ok"
            if count and count%500==0: db.commit()
        db.commit()
        return count
    finally: src.close()

def parse_channel(text,stamp):
    # Only final channel messages. Validate source ID, marker, hand scores and tags.
    n=re.search(r"#N(\d+)\b",text)
    uid=re.search(r"ID:\s*(\d+)",text)
    hands=[m for m in re.findall(r"([0-9])\s*\(([^()]*)\)",text) if any(s in m[1] for s in SUITS)]
    if not n or not uid or len(hands)!=2 or not re.search("[✅🔰]",text): raise ValueError("not_final")
    return dict(number=int(n[1]),uid="g"+uid[1],stamp=int(stamp),player=hands[0][1],banker=hands[1][1],
                scores=[int(hands[0][0]),int(hands[1][0])],raw_r=bool(re.search(r"#R\b",text)),final=True)

def rows(db):
    return [dict(r) for r in db.execute("SELECT * FROM events ORDER BY seq")]

def audit(db):
    n,lo,hi=db.execute("SELECT count(*),min(seq),max(seq) FROM events").fetchone()
    return dict(rounds=n,missing=(hi-lo+1-n if n else 0),first=lo,last=hi,
      days=[dict(r) for r in db.execute("SELECT day,count(*) n,min(number) first,max(number) last FROM events GROUP BY day ORDER BY day")],
      reviews={r[0]:r[1] for r in db.execute("SELECT reason,count(*) FROM reviews GROUP BY reason")},
      revisions=db.execute("SELECT count(*) FROM revision_log").fetchone()[0])
