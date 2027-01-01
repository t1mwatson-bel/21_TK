"""Reproducible null: independent randomly generated hands, no future association."""
import json, random,time,tempfile,resource
from pathlib import Path
from intelligence.storage import connect
from intelligence.research import screen,freeze
rng=random.Random(920271)
ranks="A 2 3 4 5 6 7 8 9 10 J Q K".split(); suits="♠♣♦♥"
def hand():
    return "".join(rng.choice(ranks)+rng.choice(suits) for _ in range(rng.choice([2,3])))
h=[dict(seq=i,player=hand(),banker=hand()) for i in range(10000)]
start=time.monotonic();report=screen(h)
with tempfile.TemporaryDirectory() as d:
    with connect(Path(d)/"null.sqlite3") as db:
        selected=freeze(db,report,h)
print(json.dumps(dict(games=len(h),attempted=report["tested"],eligible=report["eligible"],selected=selected,seconds=round(time.monotonic()-start,2),peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)))
