import sys,os,time,tempfile,threading,random
sys.path.insert(0,os.environ.get("SRC","/home/claude/pkg/Organizer_2.9/1_Project"))
import app_backend as ab
from pathlib import Path
rnd=random.Random(int(sys.argv[1]) if len(sys.argv)>1 else 1); bad=[]; cycles=int(sys.argv[2]) if len(sys.argv)>2 else 12
for c in range(cycles):
    b=ab.Backend(tempfile.mkdtemp()); N=rnd.choice([800,1500,2500]); f=Path(tempfile.mkdtemp())
    for i in range(N): (f/f"s{i}.{rnd.choice(['pdf','jpg','txt'])}").write_text(str(i%41)); os.utime(f/f"s{i}.pdf" if False else f,(time.time()-86400,)*2)
    for p in f.iterdir(): os.utime(p,(time.time()-86400,)*2)
    out={}; t=threading.Thread(target=lambda: out.update(r=b.run(f,dry_run=False,include_new=True)),daemon=True); t.start()
    target=rnd.randint(1,N//2); end=time.time()+30
    while b.progress()["moved"]<target and t.is_alive() and time.time()<end: time.sleep(0.005)
    b.request_stop(); t.join(40)
    if t.is_alive(): bad.append(f"cycle {c}: run did not stop"); continue
    moved=out["r"]["stats"]["moved"]; left=len([p for p in f.iterdir() if p.is_file()]); total=sum(1 for d,_,fs in os.walk(f) for x in fs)
    if moved+left!=N or total!=N: bad.append(f"cycle {c}: N={N} moved={moved} left={left} total={total}")
    if rnd.random()<.5:
        b.undo(f); back=len([p for p in f.iterdir() if p.is_file()])
        if back!=N: bad.append(f"cycle {c}: undo restored {back}/{N}")
    else:
        r2=b.run(f,dry_run=False,include_new=True); 
        if len([p for p in f.iterdir() if p.is_file()])!=0: bad.append(f"cycle {c}: rerun after stop left files loose")
print(f"stop-button cycles: {cycles}, problems: {len(bad)}")
for x in bad[:6]: print(" ",x)
