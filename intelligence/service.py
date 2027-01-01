"""One independent worker, persistent data, optional read-only Telegram channel listener."""
import argparse
import collections
import fcntl
import json
import logging
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from . import VERSION
from . import notifications
from .models import walk
from .storage import connect,import_sqlite,ingest,parse_channel,meta,put,rows,audit,review,position
from .research import baseline,screen,freeze,validate,live_event,candidates_report,MIN_HISTORY,REVIEW_EVERY

LOG=logging.getLogger("intelligence")
DATA=Path(os.environ.get("INTELLIGENCE_DATA_DIR","/app/data/intelligence"))
DB=DATA/"intelligence.sqlite3"
POSITIONS=os.environ.get("INTELLIGENCE_POSITION_ORDER_VERIFIED","0")=="1"
ARCHIVE_NAME="baccarat_rounds_archive_20261230.sqlite3"

def archive_source(path,configured=""):
    if configured.strip(): return Path(configured.strip())
    candidate=Path(path).parent.parent/ARCHIVE_NAME
    return candidate if candidate.is_file() else None

def refresh(db,force=False):
    history=rows(db); a=audit(db)
    if not history:
        put(db,"report",dict(version=VERSION,data=a,baseline=[],research={},candidates=[],price_coverage=0,roi=None))
        db.commit()
        return
    old=meta(db,"report",{})
    scan=old.get("research",{})
    last=meta(db,"scan_count",0)
    # Score frozen candidates before discovering new ones.
    validate(db,history,POSITIONS)
    if force or not scan or len(history)-last>=REVIEW_EVERY:
        begun=time.monotonic()
        scan=screen(history,POSITIONS)
        scan["seconds"]=round(time.monotonic()-begun,3)
        scan["as_of"]=history[-1]["seq"]
        # Never pass reported card positions as verified ones.
        freeze(db,scan,history,POSITIONS)
        put(db,"scan_count",len(history))
    # Position-dependent reproductions explicitly marked experimental.
    put(db,"report",dict(version=VERSION,data=a,updated=int(time.time()),baseline=baseline(history,True),
        positions_verified=POSITIONS,research=scan,candidates=candidates_report(db),models=walk(history),
        minimum_history=MIN_HISTORY,price_coverage=0,roi=None,virtual_only=True,
        price_fixture=dict(observations=113,visibly_labeled=85,unverified=28,eligible=0),
        source=meta(db,"source_status","waiting"),priority_count=sum(c["status"]=="confirmed" for c in candidates_report(db)),
        note="Позиционные базовые правила — только аудит исходного порядка сообщений. Нет проверенной линии."
        ))
    db.commit()

def source_config():
    """Use only the system-provided token of this isolated Bot_TK instance."""
    token=os.environ.get("BOT_TOKEN","").strip()
    channel=os.environ.get("INTELLIGENCE_SOURCE_CHANNEL","").strip()
    publishing=os.environ.get("BOT_TOKEN_PROGNOZ","").strip()
    if token and publishing and token==publishing:
        return "",channel,"telegram_shared_token"
    return token,channel,"telegram_waiting" if token and channel else "waiting_for_source"

def poll(db,token,channel):
    """Read only getUpdates. Never send or edit any message."""
    offset=meta(db,"telegram_offset",0)
    params=urllib.parse.urlencode(dict(offset=offset,timeout=20,allowed_updates=json.dumps(["channel_post","edited_channel_post"])))
    url="https://api.telegram.org/bot"+token+"/getUpdates?"+params
    with urllib.request.urlopen(url,timeout=30) as f:
        answer=json.load(f)
    if not answer.get("ok"): raise RuntimeError("source_error")
    changed=0
    received=False
    matched=duplicates=rejected=0
    last_round=None
    for update in answer["result"]:
        msg=update.get("channel_post") or update.get("edited_channel_post") or {}
        chat=msg.get("chat",{})
        if str(chat.get("id"))==channel or (channel.startswith("@") and "@"+str(chat.get("username","")).lower()==channel.lower()):
            matched+=1
            text=msg.get("text") or msg.get("caption") or ""
            try:
                row=parse_channel(text,msg.get("date"))
                status=ingest(db,row,source="telegram")
                if status in ("ok","duplicate"):
                    received=True
                    if status=="ok":
                        changed+=1
                        seq,day=position(row["number"],row["stamp"])
                        last_round=(day,row["number"])
                        live_event(db,seq,POSITIONS)
                    else:duplicates+=1
                else:rejected+=1
            except (ValueError,TypeError):
                rejected+=1
                if "#N" in text: review(db,"pending_or_invalid",dict(message_id=msg.get("message_id"),text=text))
        put(db,"telegram_offset",max(offset,update["update_id"]+1))
        offset=max(offset,update["update_id"]+1)
    if received: put(db,"telegram_last_valid",int(time.time()))
    last=meta(db,"telegram_last_valid",0)
    put(db,"source_status","telegram_connected" if last and time.time()-last<180 else "telegram_waiting")
    put(db,"heartbeat",int(time.time()))
    db.commit()
    if changed:
        counts=dict(db.execute("SELECT source,count(*) FROM events GROUP BY source"))
        LOG.info("Telegram accepted: +%d | last=%s #N%d | total=%d | live=%d",changed,last_round[0],last_round[1],sum(counts.values()),counts.get("telegram",0))
    if rejected:
        LOG.info("Telegram source: matched=%d, duplicates=%d, rejected=%d",matched,duplicates,rejected)
    return changed

def worker(path,stop):
    db=connect(path)
    token,channel,telegram_state=source_config()
    telegram_blocked=telegram_state=="telegram_shared_token"
    put(db,"telegram_last_valid",0)
    configured_source=os.environ.get("INTELLIGENCE_SOURCE_SQLITE","").strip()
    source=archive_source(path,configured_source)
    jsonl=os.environ.get("INTELLIGENCE_SOURCE_JSONL","").strip()
    enabled=os.environ.get("INTELLIGENCE_ENABLED","1")=="1"
    if not enabled: put(db,"source_status","disabled")
    else: put(db,"source_status",telegram_state)
    db.commit()
    forecast_channel=os.environ.get("INTELLIGENCE_FORECAST_CHANNEL","").strip()
    destination=None; last_channel_check=0
    if not enabled or not forecast_channel:
        put(db,"forecast_status","disabled");db.commit()
    last_snapshot=0; last_report=0; imported_signature=None
    LOG.info("Laboratory source: archive=%s, telegram=%s, forecast_channel=%s", bool(source), bool(token and channel),bool(forecast_channel))
    LOG.info("Web access: %s", "password configured" if len(os.environ.get("INTELLIGENCE_WEB_PASSWORD",""))>=12 else "password missing or shorter than 12 characters")
    counts=dict(db.execute("SELECT source,count(*) FROM events GROUP BY source"))
    LOG.info("Stored rounds: total=%d, telegram=%d, archive=%d",sum(counts.values()),counts.get("telegram",0),counts.get("archive",0))
    last_status_log=0
    while not stop.is_set():
        changed=0
        try:
            source=archive_source(path,configured_source)
            if enabled and source and time.time()-last_snapshot>=60:
                st=source.stat()
                wal=Path(str(source)+"-wal")
                ws=wal.stat() if wal.exists() else None
                sig=(str(source),st.st_size,st.st_mtime_ns,ws.st_size if ws else 0,ws.st_mtime_ns if ws else 0)
                if imported_signature!=sig:
                    imported=import_sqlite(db,source)
                    changed+=imported
                    imported_signature=sig
                    LOG.info("Archive import: %d new rounds, %d total",imported,audit(db)["rounds"])
                last_snapshot=time.time()
                if not ((token and channel) or telegram_blocked): put(db,"source_status","sqlite_readonly")
            if enabled and jsonl and time.time()-last_snapshot>=60:
                # The input must be an append-only, trusted finalized event file.
                with open(jsonl,encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            changed+=ingest(db,json.loads(line),source="archive")=="ok"
                last_snapshot=time.time()
                if not ((token and channel) or telegram_blocked): put(db,"source_status","jsonl_readonly")
            if enabled and token and channel and not telegram_blocked:
                try:
                    changed+=poll(db,token,channel)
                except urllib.error.HTTPError as e:
                    # Do not compete for updates with an already-active Telegram process.
                    if e.code!=409: raise
                    telegram_blocked=True
                    put(db,"source_status","telegram_conflict")
                    LOG.warning("Telegram polling stopped: update conflict (409)")

            # Deliver only after the actual source is configured and polling is healthy.
            if enabled and forecast_channel and token and channel and not telegram_blocked:
                if destination is None and time.time()-last_channel_check>=60:
                    last_channel_check=time.time()
                    destination=notifications.setup(db,token,channel,forecast_channel)
                if destination is not None:
                    notifications.deliver(db,token,destination)
                    notifications.settle(db,token,destination)
            elif enabled and forecast_channel:
                put(db,"forecast_status","waiting_for_source")
            put(db,"heartbeat",int(time.time())); db.commit()
            if time.time()-last_status_log>=120:
                counts=dict(db.execute("SELECT source,count(*) FROM events GROUP BY source"))
                LOG.info("Status: source=%s, forecast=%s, total=%d, telegram=%d",
                    meta(db,"source_status","waiting"),meta(db,"forecast_status","disabled"),sum(counts.values()),counts.get("telegram",0))
                last_status_log=time.time()
            if changed or time.time()-last_report>=60:
                refresh(db); last_report=time.time()
            if not (enabled and token and channel) or telegram_blocked: stop.wait(10)
        except Exception as e:
            db.rollback()
            # Do not log request URLs/tokens or personal message bodies.
            LOG.warning("Worker error: %s",type(e).__name__)
            put(db,"source_status","source_error:"+type(e).__name__)
            put(db,"heartbeat",int(time.time())); db.commit()
            stop.wait(15)
    db.close()

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--db",type=Path,default=DB)
    sub=parser.add_subparsers(dest="command")
    imp=sub.add_parser("import-sqlite");imp.add_argument("source",type=Path)
    sub.add_parser("report")
    sub.add_parser("scan")
    sub.add_parser("serve")
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    args.db.parent.mkdir(parents=True,exist_ok=True)
    if args.command not in ("serve",None):
        with connect(args.db) as db:
            if args.command=="import-sqlite": print("imported",import_sqlite(db,args.source))
            if args.command in ("import-sqlite","scan"): refresh(db,True)
            print(json.dumps(meta(db,"report",{}),ensure_ascii=False,indent=2))
        return
    lock=open(args.db.parent/"worker.lock","a")
    try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError: raise SystemExit("Another intelligence instance is active")
    with connect(args.db) as db:
        if not meta(db,"report"): refresh(db)
    stop=threading.Event()
    thread=threading.Thread(target=worker,args=(args.db,stop),daemon=True);thread.start()
    try:
        from .web import serve
        serve(args.db,int(os.environ.get("PORT","3000")))
    finally: stop.set();thread.join(timeout=35);lock.close()

if __name__=="__main__": main()
