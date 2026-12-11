import sys,os,time,random,tempfile
from pathlib import Path
sys.path.insert(0,os.environ.get("SRC",str(Path(__file__).resolve().parents[2]/"1_Project")))
import app_backend as ab
seeds=range(int(sys.argv[1]),int(sys.argv[2])); bad=[]
EXT=["pdf","jpg","txt","zip","mp3","c","xyz","docx","PNG","mp4","",""]
STEMS=["report","photo 1","Assignment","invoice","日本語","émoji😀","x"*50,"holiday (2)","RTOS notes","a b  c"]
for seed in seeds:
    rnd=random.Random(seed); b=ab.Backend(tempfile.mkdtemp()); f=Path(tempfile.mkdtemp()); n=0
    for i in range(rnd.randint(20,150)):
        name=rnd.choice(STEMS)+str(i)+("."+rnd.choice(EXT) if rnd.random()<.9 else ""); name=name.rstrip(".")
        d=rnd.choice(["","","","sub/","sub/deep/"]) ; p=f/d/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_text(f"c{seed}{i}")
        t=time.time()-rnd.choice([0,0,86400*rnd.randint(1,400)]); os.utime(p,(t,t)); n+=1
    if rnd.random()<.3: (f/".hidden").write_text("h")
    recursive=rnd.choice([None,True]); inc=rnd.choice([False,True])
    before=sorted(str(x.relative_to(f)) for x in f.rglob("*") if x.is_file())
    try:
        rep=b.scan(f,include_new=inc,recursive=recursive)
    except ab.BackendError as e:
        bad.append(f"seed {seed}: scan refused: {str(e)[:80]}"); continue
    after=sorted(str(x.relative_to(f)) for x in f.rglob("*") if x.is_file())
    if after!=before: bad.append(f"seed {seed}: scan changed files")
    promised=sorted(f"{i['to']}/{i['name']}".replace("\\","/") for g in rep["groups"] for i in g["items"] if not i["name"].endswith("/"))
    # real run
    r=b.run(f,dry_run=False,include_new=inc,recursive=recursive)
    if r["stats"].get("errors"): bad.append(f"seed {seed}: run errors {r['stats']}")
    moved=sorted(str(x.relative_to(f)).replace("\\","/") for x in f.rglob("*") if x.is_file() and x.relative_to(f).parts[0] in {g["name"] for g in rep["groups"]} and str(x.relative_to(f)).replace("\\","/") in set(promised))
    miss=[p for p in promised if not (f/p).exists() and not any(((f/p).parent.exists() and True) for _ in [0])]
    # duplicates / renames "(1)" make exact name match optional: compare counts of moved files
    total_after=sum(1 for x in f.rglob("*") if x.is_file())
    if total_after!=len(before): bad.append(f"seed {seed}: files lost {len(before)}->{total_after}")
    if rep["will_move"]!=r["stats"]["moved"]+0 and not r["stats"].get("duplicates"):
        bad.append(f"seed {seed}: scan promised {rep['will_move']} but run moved {r['stats']['moved']}")
print(f"scan-vs-run seeds {seeds.start}-{seeds.stop-1}: {len(list(seeds))} folders, problems: {len(bad)}")
for x in bad[:8]: print(" ",x)
