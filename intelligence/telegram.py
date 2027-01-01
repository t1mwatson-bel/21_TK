"""Optional Telegram delivery of already registered, virtual D0 observations.

Use the same isolated Bot_TK token; no orders, no stakes, no strategy disclosure.
The destination must resolve to a different channel than the finalized data feed.
"""
import datetime as dt
import json
import logging
import time
import urllib.parse
import urllib.request

from .research import describe
from .storage import meta, put

LOG = logging.getLogger("intelligence")
SIDES = {"player": "Игрок", "banker": "Дилер"}
WINNERS = {"player":"Победа игрока", "banker":"Победа дилера", "draw":"Ничья"}
PARITY = {"0":"чётное", "1":"нечётное"}
DIRECTIONS = {"over":"больше","under":"меньше"}

def api(token, method, **params):
    body = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request("https://api.telegram.org/bot"+token+"/"+method,
                                 data=body, method="POST")
    with urllib.request.urlopen(req,timeout=10) as response:
        payload=json.load(response)
    if not payload.get("ok"):
        raise RuntimeError("telegram_api_error")
    return payload["result"]

def resolve_channel(token, channel):
    result=api(token,"getChat",chat_id=channel)
    if result.get("type")!="channel" or not isinstance(result.get("id"),int):
        raise ValueError("not_channel")
    return result["id"]

def label(feature):
    parts=feature.split(":")
    if len(parts)==2 and parts[0]=="winner": return WINNERS.get(parts[1])
    if len(parts)==2 and parts[0]=="count": return "Количество карт (игрок/дилер): "+parts[1]
    if parts[0]=="total":
        if len(parts)==2: return "Сумма очков: "+parts[1]
        if len(parts)==3 and parts[1] in DIRECTIONS: return "Сумма очков "+DIRECTIONS[parts[1]]+" "+parts[2]
    if len(parts)==3 and parts[0]=="parity" and parts[2] in PARITY:
        side="Сумма очков" if parts[1]=="total" else SIDES.get(parts[1])
        if side: return side+": "+PARITY[parts[2]]
    if parts[0] in SIDES and len(parts)>=3:
        side=SIDES[parts[0]]
        kind=parts[1]
        if len(parts)==3:
            if kind=="suit": return side+" · масть "+parts[2]
            if kind=="rank": return side+" · карта "+parts[2]
            if kind=="score": return side+" · очки "+parts[2]
            if kind=="third" and parts[2] in ("True","False"): return side+(" · три карты" if parts[2]=="True" else " · две карты")
            if kind=="handicap": return side+" · фора "+parts[2]
        if len(parts)==4 and kind=="total" and parts[2] in DIRECTIONS:
            return side+" · очки "+DIRECTIONS[parts[2]]+" "+parts[3]
    return None

def message(target, prediction, result="pending"):
    date=(dt.date(1970,1,1)+dt.timedelta(days=target//1440)).strftime("%d.%m.%Y")
    status={"pending":"⏳ Ожидает результата","hit":"✅ Д0 · совпало","miss":"❌ Д0 · не совпало",
            "gap":"⚪ Д0 · результат пока отсутствует"}[result]
    return f"🧪 Виртуальный прогноз · Д0\n#N{target%1440+1} · {date} (игровые сутки МСК)\n{prediction}\n\n{status}"

def setup(db,token,source,destination):
    """Fail closed if channels cannot be verified or refer to the same chat."""
    if not destination:
        put(db,"forecast_status","disabled"); db.commit()
        return None
    if not (token and source):
        put(db,"forecast_status","waiting_for_source"); db.commit()
        return None
    try:
        source_id=resolve_channel(token,source)
        destination_id=resolve_channel(token,destination)
        if source_id==destination_id:
            put(db,"forecast_status","same_channel"); db.commit()
            return None
    except Exception as exc:
        LOG.warning("Forecast channel verification failed: %s",type(exc).__name__)
        put(db,"forecast_status","channel_unverified"); db.commit()
        return None
    put(db,"forecast_status","ready")
    # A previous process may have crashed after Telegram accepted the request.
    # An ambiguous send is never retried, to prevent duplicate messages.
    db.execute("UPDATE telegram_outbox SET state='uncertain' WHERE state='sending'")
    db.commit()
    return destination_id

def collect(db, chat_id, now):
    """At most one virtual message per exact future target; never backfill."""
    db.execute("UPDATE telegram_outbox SET state='expired' WHERE state='queued' AND (target*60<=? OR EXISTS(SELECT 1 FROM events e WHERE e.seq=telegram_outbox.target))",(now,))
    eligible=db.execute("""
        SELECT p.target,p.candidate,p.trigger,p.created,f.config,p.cohort
        FROM plans p JOIN frozen f ON f.id=p.candidate
        WHERE p.state='pending' AND p.target>? AND p.created<p.target*60
          AND p.cohort IN ('validation','confirmed') AND f.status IN ('validation','confirmed')
          AND NOT EXISTS(SELECT 1 FROM events e WHERE e.seq=p.target)
          AND NOT EXISTS(SELECT 1 FROM telegram_outbox t WHERE t.target=p.target)
        ORDER BY p.target,CASE WHEN p.cohort='confirmed' THEN 0 ELSE 1 END,p.candidate,p.trigger
        LIMIT 1000
    """,(now//60,)).fetchall()
    for row in eligible:
        prediction=json.loads(row["config"])["target"]
        if not label(prediction):continue
        db.execute("""INSERT OR IGNORE INTO telegram_outbox
          (target,candidate,trigger,feature,chat_id,state,created)
          VALUES(?,?,?,?,?,'queued',?)""",(row["target"],row["candidate"],row["trigger"],prediction,chat_id,now))
    db.commit()

def deliver(db,token,chat_id,limit=10):
    now=int(time.time())
    collect(db,chat_id,now)
    for row in db.execute("SELECT * FROM telegram_outbox WHERE state='queued' AND chat_id=? ORDER BY target LIMIT ?",(chat_id,limit)).fetchall():
        if time.time()>=row["target"]*60 or db.execute("SELECT 1 FROM events WHERE seq=?",(row["target"],)).fetchone():
            db.execute("UPDATE telegram_outbox SET state='expired' WHERE target=?",(row["target"],));db.commit();continue
        # Commit before the network call. Never repeat an ambiguous send.
        db.execute("UPDATE telegram_outbox SET state='sending' WHERE target=?",(row["target"],));db.commit()
        try:
            result=api(token,"sendMessage",chat_id=chat_id,text=message(row["target"],label(row["feature"])))
            msgid=result["message_id"]
            if not isinstance(msgid,int):raise ValueError("missing_message_id")
        except Exception as exc:
            LOG.warning("Forecast send not confirmed: %s",type(exc).__name__)
            db.execute("UPDATE telegram_outbox SET state='uncertain' WHERE target=?",(row["target"],))
            put(db,"forecast_status","delivery_error");db.commit();break
        db.execute("UPDATE telegram_outbox SET state='sent',message_id=?,result='pending' WHERE target=?",(msgid,row["target"]))
        put(db,"forecast_status","ready");db.commit()

def settle(db,token,chat_id,limit=10):
    """Edit the same Telegram message when exact-target final data arrive."""
    latest=db.execute("SELECT max(seq) FROM events").fetchone()[0]
    if latest is None:return
    # Compare against exact final event; do not settle on an adjacent game.
    candidates=db.execute("""
      SELECT t.*,e.seq AS event_seq,e.player,e.banker FROM telegram_outbox t
      LEFT JOIN events e ON e.seq=t.target
      WHERE t.state='sent' AND t.chat_id=? AND t.target<=?
      AND (t.result IN ('pending','gap') OR e.revision>t.result_revision)
      ORDER BY t.target
    """,(chat_id,latest)).fetchall()
    done=0
    for row in candidates:
        if done>=limit:break
        event=db.execute("SELECT * FROM events WHERE seq=?",(row["target"],)).fetchone()
        if event is None:
            result="gap" if row["target"]<latest else "pending";revision=0
        else:
            result="hit" if row["feature"] in describe(dict(event),False) else "miss"
            revision=event["revision"]
        if result==row["result"]:
            if revision!=row["result_revision"]:
                db.execute("UPDATE telegram_outbox SET result_revision=? WHERE target=?",(revision,row["target"]));db.commit()
            continue
        try:
            api(token,"editMessageText",chat_id=chat_id,message_id=row["message_id"],
                text=message(row["target"],label(row["feature"]),result))
        except Exception as exc:
            LOG.warning("Forecast result edit not confirmed: %s",type(exc).__name__)
            put(db,"forecast_status","edit_error");db.commit();break
        db.execute("UPDATE telegram_outbox SET result=?,result_revision=? WHERE target=?",(result,revision,row["target"]))
        put(db,"forecast_status","ready");db.commit();done+=1
