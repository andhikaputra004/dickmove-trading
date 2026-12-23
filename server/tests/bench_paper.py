import sys, time, tempfile, statistics, cProfile, pstats, io
sys.path[:0]=['server','server/tests']
from app.paper import reducer, protocol, service
from app.lab import detector
from paper_helpers import walk, draft, csv_bytes, ms
def man(): return protocol.freeze(draft(rule={"lookback_h1":5}, window={"start_ms":ms("2027-01-11T00:00"),"end_ms":ms("2031-01-01T00:00")}), 0)["manifest"]
def reduce(rows, backend):
    e=reducer.Reducer(man(), backend=backend); t=time.perf_counter()
    for r in rows: e.apply(["bar"]+r)
    return time.perf_counter()-t, e.digest
for n in (100_000, 1_000_000):
    rows=walk(minutes=n)
    reps = 5 if n==100_000 else 1
    res={}
    for b in ("python","rust"):
        ts=[reduce(rows,b) for _ in range(reps)]
        res[b]=(statistics.median(t for t,_ in ts), ts[0][1])
    print("reducer", n, {b: round(v[0],3) for b,v in res.items()}, "digest_equal", res["python"][1]==res["rust"][1], flush=True)
rows=walk(minutes=100_000)
pr=cProfile.Profile(); pr.enable(); reduce(rows,"rust"); pr.disable()
s=io.StringIO(); pstats.Stats(pr,stream=s).sort_stats("tottime").print_stats(8); print(s.getvalue()[-1800:])
# end to end: one day appended to a journal, and a 20-day bulk import, with the replay check
for backend in ("python","rust"):
    with tempfile.TemporaryDirectory() as d:
        p=service.Paper(d, clock=iter([0]+[2_000_000_000_000]*999).__next__, backend=backend)
        a=p.create_attempt(p.freeze(draft(rule={"lookback_h1":5}))["protocol_id"])["attempt_id"]
        rows=walk(minutes=28*1440)
        parse=time.perf_counter(); data=csv_bytes(rows[:20*1440]); 
        t=time.perf_counter(); p.import_segment(a,data); bulk=time.perf_counter()-t
        t=time.perf_counter(); service.parse_segment(data); parse=time.perf_counter()-t
        days=[]
        for i in range(20,28):
            x=csv_bytes(rows[i*1440:(i+1)*1440]); t=time.perf_counter(); p.import_segment(a,x); days.append(time.perf_counter()-t)
        t=time.perf_counter(); r=p.reconcile(a); shadow=time.perf_counter()-t
        import os
        print(backend, "bulk20d", round(bulk,3), "parse", round(parse,3), "day_median", round(statistics.median(days),3), "day_max", round(max(days),3), "shadow28d", round(shadow,3), r["consistent"], "db_mb", round(os.path.getsize(d+"/paper.db")/1e6,1), "digest", p.view(a)["digest"][:12])
import resource, platform
print("maxrss_mb", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1e6, platform.machine(), platform.python_version(), os.cpu_count())
