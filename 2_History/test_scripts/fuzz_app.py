"""Random-operation stress test of the app logic: whatever happens, no file is lost, settings stay valid,
and undoing every run brings every original file back."""
import sys,os,tempfile,time,json,random,shutil,hashlib
SRC=os.environ.get("SRC","/home/claude/pkg/Organizer_2.8.1/1_Project")
sys.path.insert(0,SRC)
import app_backend as ab, organizer
from pathlib import Path
SEEDS=range(int(sys.argv[1]),int(sys.argv[2])); STEPS=int(sys.argv[3]) if len(sys.argv)>3 else 40
EXT=["pdf","jpg","txt","zip","mp3","c","xyz","docx","PNG","mp4","",""]
STEMS=["report","photo 1","Assignment 3","invoice_77","日本語","émoji😀","a b  c","tax 2025","RTOS notes","x"*60,"holiday (2)","IMG_0001"]
def allfiles(p): return [x for x in Path(p).rglob("*") if x.is_file()]
def digest(p): return sorted(hashlib.md5(x.read_bytes()).hexdigest() for x in allfiles(p))
fails=[]
def check(seed,step,op,cond,msg):
    if not cond: fails.append(f"seed {seed} step {step} [{op}]: {msg}")
for seed in SEEDS:
    rnd=random.Random(seed); home=Path(tempfile.mkdtemp()); b=ab.Backend(home); folder=Path(tempfile.mkdtemp()); counter=0; created=set()
    b.set_options(on_conflict=rnd.choice(["rename","skip"]))
    contents={}
    def newfile():
        global counter
        counter+=1; n=f"{rnd.choice(STEMS)}{counter}"+("."+rnd.choice(EXT) if rnd.random()<.9 else ""); n=n.rstrip(".")
        if n.startswith("."): n="f"+n
        fp=folder/n; fp.write_text(f"c{seed}-{counter}-{rnd.randint(0,3)}"); t=time.time()-rnd.randint(1,500)*86400; os.utime(fp,(t,t)); created.add(n)
    def snapshot(): return digest(folder)
    for _ in range(rnd.randint(5,15)): newfile()
    before_all=None
    for step in range(STEPS):
        op=rnd.choice(["files","preview","run","run","undo","undo_run","restore","preset","rule_ok","rule_bad","rule_del","rule_move","rule_toggle","topics","watch","options","options_bad","pause","resume","export_import","reset","where","history"])
        try:
            if op=="files":
                for _ in range(rnd.randint(1,6)): newfile()
            elif op=="preview":
                snap=snapshot(); r=b.run(folder,dry_run=True,include_new=True); check(seed,step,op,snapshot()==snap,"preview changed files")
            elif op=="run":
                r=b.run(folder,dry_run=False,include_new=True); check(seed,step,op,r["stats"].get("errors",0)==0,f"errors {r['stats']}")
            elif op=="undo": b.undo(folder)
            elif op=="undo_run":
                h=b.history(folder)
                if h: b.undo(folder,rnd.choice(h)["run"])
            elif op=="restore":
                fs=[x.name for x in allfiles(folder)]
                if fs: b.restore(folder,[rnd.choice(fs)])
            elif op=="preset": b.apply_preset(rnd.choice([p["key"] for p in b.list_presets()]))
            elif op=="rule_ok":
                b.add_rule({"name":f"r{step}","extensions":[rnd.choice(["pdf","jpg","xyz","txt"])],"patterns":rnd.choice([[],["a*"],["*1*"]]),"dest":rnd.choice(["Mine","A/B","Ünï","x y"]),"subfolders":rnd.choice([[],["year"],["extension"]])})
            elif op=="rule_bad":
                cfg_before=b.config_path.read_bytes()
                try: b.add_rule(rnd.choice([{"name":"x","extensions":["pdf"],"dest":"../up"},{"name":"x","dest":"y"},{"name":"x","regex":"(a+)+$","dest":"y"},{"name":"","extensions":["a"],"dest":"y"},{"name":"x","extensions":["a"],"dest":"/abs"}])); check(seed,step,op,False,"bad rule accepted")
                except ab.BackendError: check(seed,step,op,b.config_path.read_bytes()==cfg_before,"settings changed by a rejected rule")
            elif op=="rule_del":
                n=len(b.rule_rows())
                if n>3: b.delete_rule(rnd.randrange(n))
            elif op=="rule_move": b.move_rule(rnd.randrange(len(b.rule_rows())),rnd.choice([-1,1]))
            elif op=="rule_toggle":
                i=rnd.randrange(len(b.rule_rows())); b.set_rule_enabled(i,not b.rule_rows()[i]["enabled"])
            elif op=="topics": b.set_topics({rnd.choice(["Taxes","Work","Fun"]):[rnd.choice(["tax","report","photo"]),"holiday"]})
            elif op=="watch":
                w=Path(tempfile.mkdtemp()); b.add_watch(w); 
                if rnd.random()<.5: b.remove_watch(str(w))
            elif op=="options": b.set_options(min_age_seconds=rnd.choice([0,5,30]),recursive=rnd.choice([False,True]))
            elif op=="options_bad":
                try: b.set_options(on_conflict="weird"); check(seed,step,op,False,"bad option accepted")
                except ab.BackendError: pass
            elif op=="pause": b.snooze(rnd.choice(["30m","1h","forever"]))
            elif op=="resume": b.resume()
            elif op=="export_import":
                f=Path(tempfile.mkdtemp())/"s.json"; b.export_settings(f); b.import_settings(f)
            elif op=="reset": b.reset_to_standard()
            elif op=="where": b.where_would_go(rnd.choice(["a.pdf","x.xyz","日本.jpg","noext"]))
            elif op=="history": b.history(folder)
        except ab.BackendError as e:
            if op not in("rule_bad","options_bad","pause"): fails.append(f"seed {seed} step {step} [{op}]: unexpected BackendError {str(e)[:80]}")
        except Exception as e:
            fails.append(f"seed {seed} step {step} [{op}]: CRASH {type(e).__name__}: {str(e)[:100]}")
        # invariants after every step
        try: b.load_config(); b.rule_rows()
        except Exception as e: fails.append(f"seed {seed} step {step} [{op}]: settings unreadable: {str(e)[:80]}")
        if op in ("run",):
            n=len(allfiles(folder)); 
            if n<len(created): fails.append(f"seed {seed} step {step} [{op}]: files lost {len(created)} -> {n}")
    b.resume()
    # final: undo every run -> every original name must be back and nothing lost
    guard=0
    while b.history(folder) and guard<100: b.undo(folder); guard+=1
    names={x.name for x in allfiles(folder) if x.parent==folder}
    missing=created-names
    if missing: fails.append(f"seed {seed} final: {len(missing)} files not back at their original name after undoing everything, e.g. {sorted(missing)[:3]}")
    if len(allfiles(folder))<len(created): fails.append(f"seed {seed} final: files lost {len(created)} -> {len(allfiles(folder))}")
print("seeds",SEEDS.start,"-",SEEDS.stop-1,"| failures:",len(fails))
for f in fails[:15]: print(" ",f[:200])
