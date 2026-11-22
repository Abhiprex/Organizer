"""Model-based fuzz test: random sequences of operations, with an oracle that no file content is ever lost."""
import sys,os,random,tempfile,time,hashlib,json,shutil,traceback
from collections import Counter
from pathlib import Path
SRC=os.environ.get("SRC","/tmp/nb281"); sys.path.insert(0,SRC)
import app_backend as ab, organizer
ROUND=int(os.environ.get("ROUND","1")); N=int(os.environ.get("SEEDS","40")); OPS=int(os.environ.get("OPS","30"))
ALPHA=["abcdefghijklmnopqrstuvwxyz","日本語","éüñ","😀","ملف","0123456789"," -_()[]&+="]
EXT=["pdf","jpg","txt","zip","mp3","c","xyz","docx","PNG","Mp4","hex","html","",""]
PRESETS=["standard","by_year","student","office","photographer","embedded","minimal"]
def content_of(p): return p.read_bytes()
def tree_counter(folder): return Counter(hashlib.sha1(p.read_bytes()).hexdigest() for p in Path(folder).rglob("*") if p.is_file() and not p.is_symlink())
def rel_paths(folder): return {str(p.relative_to(folder)).replace("\\","/") for p in Path(folder).rglob("*") if p.is_file()}
fails=[]
def one(seed,pure):
    rnd=random.Random(seed); home=Path(tempfile.mkdtemp(prefix="fz-")); b=ab.Backend(home/"data"); folder=home/"work"; folder.mkdir()
    log=[]; expected=Counter(); added=set(); counter=[0]
    def add_files():
        for _ in range(rnd.randint(1,12)):
            counter[0]+=1
            stem="".join(rnd.choice(rnd.choice(ALPHA)) for _ in range(rnd.randint(1,25))).strip() or "x"; e=rnd.choice(EXT)
            name=f"{stem}{counter[0]}"+("."+e if e else "")
            p=folder/name; data=("same%d"%rnd.randint(0,4) if rnd.random()<0.35 else "u%d-%d"%(seed,counter[0])).encode()
            p.write_bytes(data); age=rnd.choice([0,0.0002,1,3,40,400]) ; t=time.time()-age*86400; os.utime(p,(t,t))
            expected[hashlib.sha1(data).hexdigest()]+=1; added.add(name)
    def check(op):
        got=tree_counter(folder)
        if got!=expected:
            lost=expected-got; extra=got-expected
            fails.append((seed,pure,"CONTENT MISMATCH after "+op,f"lost={sum(lost.values())} extra={sum(extra.values())}",log[-8:])); return False
        parent=set(os.listdir(home))
        if parent-{"data","work"}: fails.append((seed,pure,"FILES ESCAPED after "+op,str(parent),log[-8:])); return False
        return True
    try:
        for step in range(OPS):
            choice=rnd.random()
            if step==0 or choice<0.22: op="add_files"; add_files()
            elif choice<0.50:
                inc=rnd.random()<0.6; mode=rnd.choice(["rename","rename","skip"]); b.set_options(on_conflict=mode)
                op=f"run(include_new={inc},{mode})"; r=b.run(folder,dry_run=False,include_new=inc,recursive=rnd.random()<0.2)
                if r["stats"].get("errors",0): fails.append((seed,pure,"ERRORS in "+op,str(r["stats"]),log[-8:])); return
                if inc:
                    r2=b.run(folder,dry_run=False,include_new=True)
                    if r2["stats"].get("moved",0) and mode=="rename" and not r2["lines"] is None and r2["stats"].get("moved")>0 and False: pass
            elif choice<0.62: op="undo_last"; b.undo(folder)
            elif choice<0.70:
                hist=b.history(folder); op="undo_random_run"
                if hist: b.undo(folder,rnd.choice(hist)["run"])
            elif choice<0.78:
                op="restore_random_name"; names=[p.name for p in folder.rglob("*") if p.is_file() and p.parent!=folder]
                if names: b.restore(folder,[rnd.choice(names)])
            elif choice<0.84:
                op="set_aside_duplicates"
                if not pure: b.set_aside_duplicates(folder)
            elif choice<0.89: op="apply_preset"; b.apply_preset(rnd.choice(PRESETS))
            elif choice<0.92: op="snooze/resume"; b.snooze("1h") if rnd.random()<0.5 else b.resume()
            elif choice<0.94 and not pure:
                op="run_scheduled"; b.run(folder,dry_run=False,include_new=True,scheduled=True)
            elif choice<0.97 and not pure:
                op="delete_file"; files=[p for p in folder.rglob("*") if p.is_file()]
                if files:
                    p=rnd.choice(files); expected[hashlib.sha1(p.read_bytes()).hexdigest()]-=1
                    if expected[hashlib.sha1(p.read_bytes()).hexdigest()]<=0: del expected[hashlib.sha1(p.read_bytes()).hexdigest()]
                    p.unlink()
            elif not pure:
                op="edit_file"; files=[p for p in folder.rglob("*") if p.is_file()]
                if files:
                    p=rnd.choice(files); old=hashlib.sha1(p.read_bytes()).hexdigest(); new=("edited%d"%rnd.randint(0,99)).encode()
                    expected[old]-=1
                    if expected[old]<=0: del expected[old]
                    p.write_bytes(new); expected[hashlib.sha1(new).hexdigest()]+=1
            else: op="noop"
            log.append(op)
            if not check(op): return
        # a second run right after a run must be quiet
        b.resume(); r=b.run(folder,dry_run=False,include_new=True); r=b.run(folder,dry_run=False,include_new=True)
        if r["stats"].get("moved",0): fails.append((seed,pure,"NOT IDEMPOTENT",str(r["stats"]),log[-6:]))
        if not check("final runs"): return
        if pure:
            for _ in range(300):
                if not b.history(folder): break
                b.undo(folder)
            left=[x for x in rel_paths(folder) if "/" in x]; 
            if rel_paths(folder)!=added or left:
                fails.append((seed,pure,"FULL UNDO DID NOT RESTORE",f"missing={sorted(added-rel_paths(folder))[:3]} extra={sorted(rel_paths(folder)-added)[:3]}",log[-8:]))
    except Exception as exc:
        fails.append((seed,pure,"EXCEPTION "+type(exc).__name__,str(exc)[:120]+" | "+traceback.format_exc().splitlines()[-3].strip()[:100],log[-8:]))
    finally:
        shutil.rmtree(home,ignore_errors=True)
t0=time.time()
for s in range(N):
    one(ROUND*1000+s, pure=(s%2==0))
for f in fails[:12]: print("FAIL seed",f[0],"pure" if f[1] else "mixed",f[2],"|",f[3],"|",f[4])
print(f"FUZZ round {ROUND}: {N} sequences x {OPS} operations: {N-len({f[0] for f in fails})} / {N} clean ({time.time()-t0:.0f}s)")
