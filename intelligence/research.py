"""Exploratory exact-offset scanner + forward frozen validation.
No inference of real odds, no real bets, no external AI.
"""
import collections
import hashlib
import heapq
import math
import random
import time
from .storage import SUITS,MIRROR,hand,score,winner,meta,put

OFFSETS=tuple(range(1,51))+(60,90,120,180,360,720,1440)
DEPTHS=(100,250,500,1000,2000,5000,10000,20000,30000,50000)
MIN_HISTORY=10000
MIN_TRAIN=200
REVIEW_EVERY=500
MIN_VALID=500
WINDOWS=(30,50,100,200,500)
RANKS=("A","2","3","4","5","6","7","8","9","10","J","Q","K")

def describe(row,positions=False):
    p,b=hand(row["player"]),hand(row["banker"])
    ps,bs=score(p),score(b)
    w=winner(ps,bs); total=ps+bs
    f={f"winner:{w}",f"count:{len(p)}/{len(b)}",f"total:{total}",f"parity:total:{total%2}"}
    for line in range(7,14):
        f.add(f"total:{'over' if total>line else 'under'}:{line}.5")
    for side,cards,s,other in (("player",p,ps,bs),("banker",b,bs,ps)):
        f.update((f"{side}:score:{s}",f"parity:{side}:{s%2}",f"{side}:third:{len(cards)==3}"))
        for line in range(2,8): f.add(f"{side}:total:{'over' if s>line else 'under'}:{line}.5")
        for h in (-3.5,-2.5,-1.5,1.5,2.5,3.5):
            if s+h>other: f.add(f"{side}:handicap:{h:+.1f}")
        for i,(r,suit) in enumerate(cards,1):
            f.update((f"{side}:rank:{r}",f"{side}:suit:{suit}"))
            if positions: f.update((f"{side}:pos{i}:rank:{r}",f"{side}:pos{i}:suit:{suit}"))
        counts=collections.Counter(r for r,_ in cards)
        for r,num in counts.items():
            if num>1: f.add(f"{side}:repeat:{r}")
        six=[(i,s) for i,(r,s) in enumerate(cards,1) if r=="6"]
        if len(six)==1:
            i,s=six[0]
            key=f"six:{side}:{s}"
            f.update((key, f"{key}:n{len(cards)}",f"{key}:winner:{w}"))
            if positions: f.update((f"{key}:pos{i}",f"{key}:pos{i}:n{len(cards)}:winner:{w}",f"{key}:pos{i}:n{len(cards)}"))
        elif len(six)>1: f.add(f"six:{side}:multiple")
    if positions:
        r=p[0][0]
        if (r=="Q" and len(p)==len(b)==2) or (r in "JKA" and len(p)==3):
            f.add("royal:"+r)
    return f

def anomaly(row):
    p,b=hand(row["player"]),hand(row["banker"])
    return len(p)==len(b)==2 or score(p)==score(b)

def baseline(history,positions=False):
    """Fixed reproduction; historical comparisons only, not a publication system."""
    by={r["seq"]:r for r in history}; results={}; newest=max(by,default=0)
    for t,r in by.items():
        p,b=hand(r["player"]),hand(r["banker"])
        picks=[]
        if t-1 in by and t+1 in by and not anomaly(by[t-1]) and not anomaly(by[t+1]):
            for side,cards in (("SIX PLAYER",p),("SIX DEALER",b)):
                six=[s for rank,s in cards if rank=="6"]
                if len(six)!=1: continue
                special=side=="SIX PLAYER" or (positions and len(p)==3 and len(b)==2 and b[0][0]=="6")
                if special and anomaly(r): continue
                picks.append((side,six[0],MIRROR[six[0]],15))
        if positions:
            first=p[0][0]
            if first=="Q" and len(p)==len(b)==2 or first in ("J","K","A") and len(p)==3:
                picks.append(("ROYAL "+first,None,dict(J="♣",Q="♦",K="♥",A="♠")[first],5))
        for name,direct,suit,offset in picks:
            key=results.setdefault(name,dict(name=name,signals=0,settled=0,hits=0,random_hits=0,missing=0,pending=0,steps=[0]*4,closed_loss=0,series_gap=0,series_open=0,mirror=[0]*4))
            key["signals"]+=1
            due=t+offset
            if due not in by:
                key["pending" if due>newest else "missing"]+=1
                continue
            cards={s for _,s in hand(by[due]["player"])}
            hit=suit in cards
            key["settled"]+=1; key["hits"]+=hit
            random_suit=SUITS[hashlib.sha256(("control-v2:"+r["uid"]+name).encode()).digest()[0]%4]
            key["random_hits"]+=random_suit in cards
            pair=direct if direct else MIRROR[suit]
            key["mirror"][2*int(pair in cards)+int(hit)]+=1
            for i in range(4):
                if due+i not in by:
                    key["series_open" if due+i>newest else "series_gap"]+=1
                    break
                if suit in {s for _,s in hand(by[due+i]["player"])}:
                    key["steps"][i]+=1; break
            else: key["closed_loss"]+=1
    return list(results.values())

def bits(history,positions=False):
    start=history[0]["seq"]
    flags=collections.defaultdict(int); valid=0
    for r in history:
        shift=r["seq"]-start
        bit=1<<shift
        valid|=bit
        for k in describe(r,positions): flags[k]|=bit
    return start,valid,flags

def targets(key):
    # A bounded, explicit cross-family universe (no arbitrary feature combinations).
    if key.startswith("six:") or key.startswith("royal:"):
        return [f"{s}:suit:{v}" for s in ("player","banker") for v in SUITS]
    return None

def screen(history,positions=False,limit=60):
    if not history: return dict(tested=0,eligible=0,top=[],depths=[])
    # Keep memory bounded by schedule span, not just row count.
    newest=history[-1]["seq"]
    history=[r for r in history if r["seq"]>=newest-49999]
    start,valid,flags=bits(history,positions)
    depths=[d for d in DEPTHS if len(history)>=d]
    if len(history) not in depths: depths.append(len(history))
    span=newest-start+1
    outcomes=[k for k in flags if not ("pos" in k or k.startswith(("six:","royal:","repeat:")) or ":repeat:" in k)]
    top=[]; tested=eligible=0; serial=0
    # All available evidence is descriptive; this ranks effect sizes, not significance.
    for depth in depths:
        segment=valid & ~((1<<max(0,history[-depth]["seq"]-start))-1)
        for offset in OFFSETS:
            available=(segment>>offset)&segment
            an=available.bit_count()
            if an<MIN_TRAIN: continue
            shifted={k:(flags[k]>>offset)&available for k in outcomes}
            base={k:v.bit_count()/an for k,v in shifted.items()}
            for trigger,mask in flags.items():
                sample=mask&available; n=sample.bit_count()
                allowed=targets(trigger) or outcomes
                tested+=len(allowed)
                if n<MIN_TRAIN: continue
                for target in allowed:
                    if target not in shifted: continue
                    eligible+=1
                    rate=(sample&shifted[target]).bit_count()/n
                    b=base[target]
                    if not 0<b<1 or rate<=b: continue
                    z=(rate-b)*math.sqrt(n/(b*(1-b)))
                    serial+=1
                    item=(z,serial,dict(trigger=trigger,target=target,offset=offset,depth=depth,n=n,rate=rate,baseline=b,z=z))
                    if len(top)<limit: heapq.heappush(top,item)
                    elif z>top[0][0]: heapq.heapreplace(top,item)
    ranked=[x[2] for x in sorted(top,reverse=True)]
    return dict(tested=tested,eligible=eligible,top=ranked,depths=depths)

def control_hit(config,target,by,flags):
    # Deterministic matched time block control, outcome selected before looking at outcomes.
    # Previous 60-schedule-game block, never use a future event; compare on same outcome.
    rng=random.Random(f"control-v2:{config['target']}:{target}")
    pool=[i for i in range(target-60,target) if i in by]
    if not pool: return None
    return int(config["target"] in flags[rng.choice(pool)])

def freeze(db,scan,history,positions=False):
    if len(history)<MIN_HISTORY: return 0
    boundary=history[-1]["seq"]
    if boundary-meta(db,"last_selection",-10**12)<REVIEW_EVERY: return 0
    import json
    put(db,"last_selection",boundary)
    # Extremely conservative discovery gate. Validation is separate; z only screens.
    cutoff=math.sqrt(2*math.log(max(1,scan["tested"])/.01))
    n=0
    for c in scan["top"][:10]:
        if c["z"]<cutoff: continue
        if not positions and ("pos" in c["trigger"] or c["trigger"].startswith("royal:")): continue
        config={k:c[k] for k in ("trigger","target","offset","depth")}
        # Never change a frozen variant silently.
        previous=[row for row in db.execute("SELECT * FROM frozen ORDER BY id DESC") if all(json.loads(row["config"]).get(k)==v for k,v in config.items())]
        if previous and (previous[0]["status"]!="shadow" or boundary-previous[0]["boundary"]<REVIEW_EVERY): continue
        config["version"]=len(previous)+1
        horizon=max(MIN_VALID,math.ceil(10/max(.0001,(c["rate"]-c["baseline"])**2)))
        db.execute("INSERT INTO frozen(config,boundary,horizon,baseline,created) VALUES(?,?,?,?,?)",
                   (json.dumps(config,sort_keys=True),boundary,horizon,c["baseline"],int(time.time())))
        n+=1
    return n

def live_event(db,seq,positions=False):
    """Record immutable hypotheses before the target schedule slot, then settle exact due slots."""
    import json
    from .storage import rows
    row=db.execute("SELECT * FROM events WHERE seq=?",(seq,)).fetchone()
    if row is None:return
    r=dict(row); f=describe(r,positions)
    for plan in db.execute("SELECT * FROM plans WHERE target=? AND state IN ('pending','gap')",(seq,)).fetchall():
        candidate=db.execute("SELECT config FROM frozen WHERE id=?",(plan["candidate"],)).fetchone()
        cfg=json.loads(candidate[0])
        control=db.execute("SELECT * FROM events WHERE seq=?",(plan["control_target"],)).fetchone()
        if control is None:continue
        hit=int(cfg["target"] in f)
        ch=int(cfg["target"] in describe(dict(control),positions))
        db.execute("INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?)",(plan["candidate"],plan["trigger"],seq,hit,ch))
        db.execute("UPDATE plans SET state='settled' WHERE candidate=? AND trigger=?",(plan["candidate"],plan["trigger"]))
        db.execute("UPDATE decisions SET hit=? WHERE target=? AND candidate=?",(hit,seq,plan["candidate"]))
    db.execute("UPDATE plans SET state='gap' WHERE target<? AND state='pending'",(seq,))
    now=int(time.time())
    for c in db.execute("SELECT * FROM frozen WHERE status IN ('validation','confirmed','shadow') ORDER BY id"):
        if seq<=c["boundary"]:continue
        cfg=json.loads(c["config"])
        if cfg["trigger"] not in f:continue
        due=seq+cfg["offset"]
        # Schedule only an observation whose slot is still in the future.
        # The slot is not a verified bookmaker close time.
        if now>=due*60:continue
        count=db.execute("SELECT count(*) FROM plans WHERE candidate=? AND state!='gap'",(c["id"],)).fetchone()[0]
        if c["status"]=="validation" and count>=c["horizon"]:continue
        past=[x[0] for x in db.execute("SELECT seq FROM events WHERE seq BETWEEN ? AND ? ORDER BY seq",(seq-59,seq))]
        if not past:continue
        control=random.Random(f"control-v3:{c['id']}:{seq}").choice(past)
        db.execute("INSERT OR IGNORE INTO plans(candidate,trigger,target,control_target,created,cohort) VALUES(?,?,?,?,?,?)",
                   (c["id"],seq,due,control,now,c["status"]))
        if c["status"]=="confirmed":
            # One laboratory observation per target; deterministic earliest accepted.
            db.execute("INSERT OR IGNORE INTO decisions(target,candidate,reason) VALUES(?,?,?)",(due,c["id"],"first confirmed candidate; research only"))
    # Missing targets stay marked. A later exact final may be reviewed/reconciled manually.

def validate(db,history,positions=False):
    import json
    by={r["seq"]:r for r in history}
    dirty=meta(db,"revision_dirty",False)
    for c in db.execute("SELECT * FROM frozen ORDER BY id").fetchall():
        cfg=json.loads(c["config"])
        if dirty:
            for obs in db.execute("SELECT trigger,target,control_target FROM plans WHERE candidate=? AND state='settled'",(c["id"],)).fetchall():
                if obs["target"] in by and obs["control_target"] in by:
                    hit=int(cfg["target"] in describe(by[obs["target"]],positions))
                    ch=int(cfg["target"] in describe(by[obs["control_target"]],positions))
                    db.execute("UPDATE observations SET hit=?,control=? WHERE candidate=? AND trigger=?",(hit,ch,c["id"],obs["trigger"]))
                    db.execute("UPDATE decisions SET hit=? WHERE target=? AND candidate=?",(hit,obs["target"],c["id"]))
        obs=db.execute("SELECT o.target,o.hit,o.control,p.cohort FROM observations o JOIN plans p ON p.candidate=o.candidate AND p.trigger=o.trigger WHERE o.candidate=? ORDER BY o.target",(c["id"],)).fetchall()
        initial=[o for o in obs if o["cohort"]=="validation"]
        if c["status"]=="confirmed":
            recent=[o for o in obs if o["cohort"]=="confirmed"][-500:]
            if len(recent)==500 and sum(o["hit"]-o["control"] for o in recent)<=0:
                db.execute("UPDATE frozen SET status='shadow',reason='500 post-confirmation observations: no positive paired effect' WHERE id=?",(c["id"],))
            continue
        if c["status"]!="validation" or len(initial)<c["horizon"]:continue
        block=collections.defaultdict(list)
        for o in initial[:c["horizon"]]:block[o["target"]//60].append(o["hit"]-o["control"])
        means=[sum(v)/len(v) for v in block.values()]
        lift=sum(means)/len(means)
        bound=math.sqrt(2*math.log(1000)/len(means))
        ok=lift>bound
        db.execute("UPDATE frozen SET status=?,reason=? WHERE id=?",("confirmed" if ok else "shadow",f"block lift={lift:.4f}, conservative margin={bound:.4f}, blocks={len(means)}",c["id"]))
    put(db,"revision_dirty",False)

def candidates_report(db):
    result=[]
    for c in db.execute("SELECT * FROM frozen ORDER BY id"):
        obs=db.execute("SELECT hit,control FROM observations WHERE candidate=? ORDER BY target",(c["id"],)).fetchall()
        d=dict(c);d.update(pending=db.execute("SELECT count(*) FROM plans WHERE candidate=? AND state='pending'",(c["id"],)).fetchone()[0], n=len(obs),wins=sum(r[0] for r in obs),control=sum(r[1] for r in obs),
          windows={w:dict(n=min(w,len(obs)),hits=sum(r[0] for r in obs[-w:])) for w in WINDOWS})
        result.append(d)
    return result
