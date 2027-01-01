"""Small forward-only diagnostic comparators; never auto-promote these from history."""
import collections
import hashlib
import math
from .storage import SUITS,hand,score

def vector(row):
    p,b=hand(row["player"]),hand(row["banker"])
    return [1.0,score(p)/9,score(b)/9,len(p)/3,len(b)/3]+[float(s in {v for _,v in c}) for c in (p,b) for s in SUITS]

def walk(history,offset=15):
    """Predictions are formed from known data only; train at exact target settlement."""
    methods=("Frequency 20","Frequency 60","Pattern presence","Online logistic","Random Control")
    results={name:dict(name=name,n=0,hits=0,gap=0,pending=0) for name in methods}
    due={}; past=collections.deque(maxlen=60); groups=collections.defaultdict(lambda:collections.deque(maxlen=250))
    weights=[[0.0]*13 for _ in SUITS]; trained=0
    for row in history:
        seq=row["seq"];p=hand(row["player"]); present={s for _,s in p}
        # Expired targets are not shifted onto current result.
        for old in [d for d in due if d<seq]:
            _,_,picks=due.pop(old)
            for k in picks:results[k]["gap"]+=1
        if seq in due:
            x,key,picks=due.pop(seq)
            for k,s in picks.items():
                results[k]["n"]+=1;results[k]["hits"]+=s in present
            for i,s in enumerate(SUITS):
                w=weights[i];z=max(-25,min(25,sum(a*b for a,b in zip(w,x))))
                error=float(s in present)-1/(1+math.exp(-z))
                for j,v in enumerate(x):w[j]+=.02*(error*v-.001*w[j])
            groups[key].append(present);trained+=1
        past.append(present); x=vector(row);key="".join(sorted(present))
        picks={}
        def best(cards):
            return max(SUITS,key=lambda s:sum(s in c for c in cards))
        if len(past)>=20:picks["Frequency 20"]=best(list(past)[-20:])
        if len(past)>=60:picks["Frequency 60"]=best(past)
        if len(groups[key])>=20:picks["Pattern presence"]=best(groups[key])
        if trained>=100:picks["Online logistic"]=max(SUITS,key=lambda s:sum(a*b for a,b in zip(weights[SUITS.index(s)],x)))
        if trained>=100:picks["Random Control"]=SUITS[hashlib.sha256(("models:"+row["uid"]).encode()).digest()[0]%4]
        due[seq+offset]=(x,key,picks)
    for _,_,picks in due.values():
        for k in picks:results[k]["pending"]+=1
    return list(results.values())
