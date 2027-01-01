"""Password-protected dashboard. Flask app plus stdlib fallback for minimal hosts."""
import base64
import hmac
import html
import json
import os
import sqlite3
import time
from pathlib import Path
from .storage import meta
from . import VERSION

def snapshot(db_path):
    with sqlite3.connect(Path(db_path).resolve().as_uri()+"?mode=ro",uri=True,timeout=3) as db:
        r=meta(db,"report",{})
        r["heartbeat"]=meta(db,"heartbeat")
        r["source"]=meta(db,"source_status","waiting_for_source")
        r["forecast_delivery"]=dict(status=meta(db,"forecast_status","disabled"),
            counts={state:n for state,n in db.execute("SELECT state,count(*) FROM telegram_outbox GROUP BY state")},
            results={res:n for res,n in db.execute("SELECT result,count(*) FROM telegram_outbox WHERE state='sent' GROUP BY result")})
        return r

def authorized(header):
    password=os.environ.get("INTELLIGENCE_WEB_PASSWORD","")
    user=os.environ.get("INTELLIGENCE_WEB_USER","admin")
    if len(password)<12:return False
    try:
        kind,value=header.split(" ",1)
        if kind.lower()!="basic":return False
        return hmac.compare_digest(base64.b64decode(value,validate=True),f"{user}:{password}".encode())
    except (ValueError,TypeError):return False

def esc(x):return html.escape(str(x),quote=True)
def pct(x,n):return f"{100*x/n:.1f}%" if n else "—"
def page(r):
    a=r.get("data",{}); research=r.get("research",{}); baseline=r.get("baseline",[])
    n=a.get("rounds",0)
    health={"waiting_for_source":"Ожидает подключения источника","telegram_connected":"Telegram: поступают результаты",
            "telegram_waiting":"Telegram: ожидает подтверждённых раздач",
            "telegram_conflict":"Telegram: конфликт 409, сбор остановлен до перезапуска",
            "telegram_shared_token":"Telegram: совпадает с токеном публикации",
            "sqlite_readonly":"Импорт SQLite","jsonl_readonly":"Импорт JSONL","disabled":"Отключена"}.get(r.get("source"),"Проверить источник")
    delivery=r.get("forecast_delivery",{})
    delivery_status={"disabled":"Не настроен","waiting_for_source":"Ожидает источник","same_channel":"Каналы совпадают; публикация заблокирована",
        "channel_unverified":"Канал не подтверждён","ready":"Канал проверен","delivery_error":"Ошибка отправки","edit_error":"Ошибка обновления результата"}.get(delivery.get("status"),"Не настроен")
    def table(headers,lines):
        return "<table><thead><tr>"+"".join("<th>"+esc(x)+"</th>" for x in headers)+"</tr></thead><tbody>"+"".join("<tr>"+"".join("<td>"+esc(x)+"</td>" for x in line)+"</tr>" for line in lines)+"</tbody></table>"
    base_rows=[[b["name"],b["settled"],pct(b["hits"],b["settled"]),pct(b["random_hits"],b["settled"]),*b["steps"],b["closed_loss"],b["series_gap"],b["pending"]] for b in baseline]
    model_rows=[[m["name"],m["n"],pct(m["hits"],m["n"]),m["gap"],m["pending"]] for m in r.get("models",[])]
    candidates=[[c["id"],c["status"],f'{c["n"]}/{c["horizon"]}',pct(c["wins"],c["n"]),c["reason"]] for c in r.get("candidates",[])]
    top=[[i+1, c["trigger"].split(":")[0],c["n"],pct(c["rate"],1),pct(c["baseline"],1),f'{(c["rate"]-c["baseline"])*100:+.1f} п.п.'] for i,c in enumerate(research.get("top",[])[:15])]
    days=[[d["day"],d["n"],d["first"],d["last"]] for d in a.get("days",[])]
    reviews=[[k,v] for k,v in a.get("reviews",{}).items()]
    progress=min(100, n/100)
    header='''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="60"><title>Baccarat Intelligence</title><style>
    *{box-sizing:border-box}body{margin:0;background:#101719;color:#edf4f1;font:15px system-ui,-apple-system,sans-serif}main{max-width:1150px;margin:auto;padding:20px}header{display:flex;justify-content:space-between;align-items:center;gap:12px;border-bottom:1px solid #30413f;padding:8px 0 20px}h1{font:30px Georgia,serif;color:#d9b677;margin:0}h2{font-size:19px;margin:0 0 14px}small,.muted{color:#a7bab5}.pill{border:1px solid #397f69;border-radius:20px;padding:7px 12px;color:#75d7b8;font-size:12px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:20px 0}.card,section{background:#172326;border:1px solid #2c423e;border-radius:14px;padding:17px;margin-bottom:15px}.card{margin:0}.big{font-size:30px;font-weight:650;margin-top:8px;color:#85dbc0}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;white-space:nowrap}td,th{padding:10px 12px;border-bottom:1px solid #30413f;text-align:right}td:first-child,th:first-child{text-align:left}th{color:#a7bab5;font-size:12px}.bar{height:8px;background:#30413f;border-radius:8px;overflow:hidden;margin:12px 0}.fill{height:8px;background:#62c3a6}.notice{color:#d9b677}footer{color:#a7bab5;padding:12px 0}@media(max-width:500px){main{padding:13px}h1{font-size:24px}.card{padding:12px}.big{font-size:24px}}
    </style></head><body><main>'''
    return header+f'''<header><div><h1>♠ Baccarat Intelligence</h1><small>{esc(health)}</small></div><div class="pill">ЛАБОРАТОРИЯ</div></header>
    <div class="grid"><div class="card"><small>Раздачи</small><div class="big">{n:,}</div></div><div class="card"><small>Пропущенные номера</small><div class="big">{a.get("missing",0)}</div></div><div class="card"><small>Проверено вариантов</small><div class="big">{research.get("tested",0):,}</div></div><div class="card"><small>Реальные котировки</small><div class="big">0%</div></div></div>
    <section><h2>Готовность исследования</h2><div class="bar"><div class="fill" style="width:{progress}%"></div></div><p>{n:,} / 10 000 корректных игр · подтверждённые приоритеты: {sum(c["status"]=="confirmed" for c in r.get("candidates",[]))}</p><p class="muted">История — разведочный этап, независимая проверка обязательна. Финансовая оценка недоступна: подтверждённых цен нет.</p></section>
    <section><h2>Контроль исходных правил · история</h2><p class="muted">Позиции карт из сообщений не подтверждены источником. Д1–Д3 — только диагностическая статистика попаданий, без ставок.</p><div class="scroll">{table(["Правило","Д0 n","Д0","Случайно","Д0 +","Д1 +","Д2 +","Д3 +","Все мимо","Пропуск","Ожидает"],base_rows)}</div></section>
    <section><h2>Аналитики · частоты и лёгкая модель</h2><p class="muted">Последовательный исторический тест, не приоритет.</p><div class="scroll">{table(["Аналитик","Д0 n","Д0","Пропуск","Ожидает"],model_rows)}</div></section>
    <section><h2>Исследование</h2><p class="muted">Лучшие исторические наблюдения не являются доказанными закономерностями.</p><div class="scroll">{table(["№","Направление","n","Попадания","База","Разница"],top)}</div></section>
    <section><h2>Независимая проверка</h2><div class="scroll">{table(["Версия","Статус","Прогресс","Д0","Причина"],candidates)}</div>{'<p class="muted">Пока кандидатов нет.</p>' if not candidates else ''}</section>
    <section><h2>Данные по игровым суткам</h2><div class="scroll">{table(["День МСК","Раздач","Первый номер","Последний номер"],days)}</div></section>
    <section><h2>Telegram · виртуальные прогнозы</h2><p>{esc(delivery_status)} · отправлено: {delivery.get("counts",{}).get("sent",0)} · совпало: {delivery.get("results",{}).get("hit",0)} · не совпало: {delivery.get("results",{}).get("miss",0)} · ожидает/нет результата: {delivery.get("results",{}).get("pending",0)+delivery.get("results",{}).get("gap",0)}</p><p class="muted">Не подтверждена доставка: {delivery.get("counts",{}).get("uncertain",0)}. Прогнозы только после фиксации гипотезы; при отсутствии кандидатов сообщений нет.</p></section>
    <section><h2>Контроль качества</h2><div class="scroll">{table(["Причина","Количество"],reviews)}</div><p class="muted">Источник и история изолированы. Публикация только в явно настроенный отдельный канал. Версия {VERSION}.</p></section>
    <footer>Обновление страницы каждые 60 секунд · Только виртуальное наблюдение</footer></main></body></html>'''

def handle(path,header,db_path):
    if path=="/health":
        # Public health does not reveal strategy details, counts, or secrets.
        try:
            r=snapshot(db_path);hb=r.get("heartbeat") or 0
            return 200,"application/json",json.dumps({"version":VERSION,"worker_alive":time.time()-hb<180})
        except (sqlite3.Error,OSError):return 503,"application/json",'{"status":"unavailable"}'
    if path not in ("/","/intelligence","/api/report"): return 404,"text/plain","Not found"
    if not authorized(header):
        # Keep all research data private; give the operator a useful setup hint.
        if len(os.environ.get("INTELLIGENCE_WEB_PASSWORD",""))<12:
            return 401,"text/plain","Private laboratory. Задайте INTELLIGENCE_WEB_PASSWORD (минимум 12 символов) в настройках BotHost и примените обновление."
        return 401,"text/plain","Private laboratory. Войдите с логином и паролем, заданным в настройках BotHost."
    try:r=snapshot(db_path)
    except (sqlite3.Error,OSError):return 503,"text/plain","Laboratory starting"
    if path=="/api/report":
        # Authenticated only; never expose strategy configurations through API.
        safe={k:v for k,v in r.items() if k not in ("research","candidates")}
        safe["research"]={k:v for k,v in r.get("research",{}).items() if k!="top"}
        return 200,"application/json",json.dumps(safe,ensure_ascii=False)
    return 200,"text/html",page(r)

def create_app(db_path):
    from flask import Flask,request,Response
    app=Flask(__name__)
    @app.get("/")
    @app.get("/intelligence")
    @app.get("/api/report")
    @app.get("/health")
    def handler():
        status,typ,body=handle(request.path,request.headers.get("Authorization",""),db_path)
        response=Response(body,status=status,content_type=typ+"; charset=utf-8")
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        if status==401 and len(os.environ.get("INTELLIGENCE_WEB_PASSWORD",""))>=12: response.headers["WWW-Authenticate"]='Basic realm="Baccarat Intelligence"'
        return response
    return app

def serve(db_path,port):
    try:
        app=create_app(db_path)
    except ImportError:
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status,typ,body=handle(self.path.split("?")[0],self.headers.get("Authorization",""),db_path)
                self.send_response(status);self.send_header("Content-Type",typ+"; charset=utf-8")
                self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
                if status==401 and len(os.environ.get("INTELLIGENCE_WEB_PASSWORD",""))>=12:self.send_header("WWW-Authenticate",'Basic realm="Baccarat Intelligence"')
                self.end_headers();self.wfile.write(body.encode())
        ThreadingHTTPServer(("0.0.0.0",port),Handler).serve_forever()
    else:
        try:
            from waitress import serve as run
        except ImportError:
            app.run(host="0.0.0.0",port=port,use_reloader=False,threaded=True)
        else:run(app,host="0.0.0.0",port=port,threads=4)
