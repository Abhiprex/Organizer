import os,sys,json,random,subprocess,tempfile,shutil,time,copy
SRC0=os.environ.get("SRC","/home/claude/pkg/Organizer_2.8.1/1_Project")
import shutil as _sh, tempfile as _tf
PRJ=_tf.mkdtemp()+"/prog"; _sh.copytree(SRC0,PRJ,ignore=_sh.ignore_patterns("__pycache__","history"))   # never fuzz the real project folder
seed=int(sys.argv[1]) if len(sys.argv)>1 else 1; rnd=random.Random(seed)
SHIP=json.load(open(PRJ+"/organizer_config.json",encoding="utf-8-sig"))
bad=[]; runs=0
def run(args,home,cwd=None,timeout=40):
    global runs; runs+=1
    try:
        r=subprocess.run([sys.executable,PRJ+"/organizer.py",*args],cwd=cwd or PRJ,env={**os.environ,"ORGANIZER_HOME":home},capture_output=True,timeout=timeout,stdin=subprocess.DEVNULL)
        return r.returncode,(r.stdout+r.stderr).decode("utf-8","replace")
    except subprocess.TimeoutExpired: return "TIMEOUT",""
def mkfolder():
    p=tempfile.mkdtemp()
    for i,n in enumerate(["a.pdf","b.jpg","c.mp3","d.zip","e.xyz","日本.txt","f g.docx"]): 
        open(f"{p}/{n}","w").write(str(i)); t=time.time()-86400; os.utime(f"{p}/{n}",(t,t))
    return p
def count(p): return sum(1 for d,_,fs in os.walk(p) for x in fs)
WRONG=[None,"text",5,-3,3.5,True,[],{},["a",1],{"x":1},[[]],10**30]
def mutate(cfg):
    c=copy.deepcopy(cfg); how=rnd.choice(["drop","wrong","rule_wrong","rule_drop","dup","empty_rules","unknown","nest"])
    keys=list(c.keys())
    if how=="drop": c.pop(rnd.choice(keys),None)
    elif how=="wrong": c[rnd.choice(keys)]=rnd.choice(WRONG)
    elif how=="rule_wrong" and c.get("rules"):
        r=rnd.choice([x for x in c["rules"] if isinstance(x,dict)] or [{}]); r[rnd.choice(["name","extensions","patterns","regex","dest","subfolders","min_size_mb","max_size_mb","enabled","custom","sub_rules"])]=rnd.choice(WRONG)
    elif how=="rule_drop" and c.get("rules"):
        r=rnd.choice(c["rules"]); 
        if isinstance(r,dict): r.pop(rnd.choice(list(r.keys())),None)
    elif how=="dup" and c.get("rules"): c["rules"]=c["rules"]*2
    elif how=="empty_rules": c["rules"]=rnd.choice([[],None,"x",{}])
    elif how=="unknown": c["zzz_unknown"]={"deep":[1,2,3]}
    elif how=="nest":
        for k in ("folders","cleanup","unknown_extensions"):
            if k in c and isinstance(c[k],dict) and c[k]: c[k][rnd.choice(list(c[k].keys()))]=rnd.choice(WRONG)
    return c
# A: 150 mutated settings files
for i in range(150):
    home=tempfile.mkdtemp(); f=mkfolder(); n=count(f); cfgp=os.path.join(home,"mut.json")
    c=mutate(SHIP)
    for _ in range(rnd.randint(0,2)): c=mutate(c)
    open(cfgp,"w").write(json.dumps(c))
    rc,o=run(["-s",f,"-y","--min-age","0","-c",cfgp],home)
    if "Traceback" in o: shutil.copy(cfgp,f"/tmp/fail_cfg_{seed}_{i}.json")
    if rc=="TIMEOUT" or "Traceback" in o or rc not in (0,1,2): bad.append(f"A{i} rc={rc} {'Traceback' if 'Traceback' in o else ''} {o[-150:]!r}")
    if count(f)!=n: bad.append(f"A{i} files lost {n}->{count(f)}")
# B: 60 damaged data files
DATA=["history/runs.jsonl","history/paused.json","history/{h}","app_settings.json","organizer_config.json"]
for i in range(60):
    home=tempfile.mkdtemp(); f=mkfolder(); n=count(f)
    run(["-s",f,"-y","--min-age","0"],home)                      # makes real history + settings
    hs=[x for x in os.listdir(home+"/history") if x.endswith(".jsonl") and x!="runs.jsonl"]
    target=rnd.choice(["history/runs.jsonl","history/paused.json","history/"+(hs[0] if hs else "runs.jsonl"),"app_settings.json","organizer_config.json"])
    path=os.path.join(home,target); os.makedirs(os.path.dirname(path),exist_ok=True)
    kind=rnd.choice(["truncate","garbage","binary","empty","delete","hugeline","badutf8","json_wrong"])
    data=open(path,"rb").read() if os.path.exists(path) else b""
    if kind=="truncate": data=data[:rnd.randint(0,max(1,len(data)-1))]
    elif kind=="garbage": k=rnd.randint(0,len(data)); data=data[:k]+b"{garbage\n[[[\n"+data[k:]
    elif kind=="binary": data=bytes(rnd.randrange(256) for _ in range(300))
    elif kind=="empty": data=b""
    elif kind=="hugeline": data=b'{"run":"'+b"x"*500000+b'"}\n'+data
    elif kind=="badutf8": data=b"\xff\xfe\x00\xd8"+data
    elif kind=="json_wrong": data=rnd.choice([b"[]",b"null",b'"text"',b"12",b'{"run":1}\n{"src":null}'])
    if kind=="delete": 
        if os.path.exists(path): os.remove(path)
    else: open(path,"wb").write(data)
    for args in (["-s",f,"--history"],["-s",f,"-y","--undo"],["--doctor"],["--status"],["-s",f,"-y","--min-age","0"],["--resume"],["--snooze","1h"]):
        rc,o=run(args,home)
        if rc=="TIMEOUT" or "Traceback" in o: bad.append(f"B{i} {kind} on {target}: {' '.join(args[-2:])} rc={rc} {o[-200:]!r}")
    if count(f)!=n: bad.append(f"B{i} {kind} on {target}: files lost {n}->{count(f)}")
# C: 80 random argument combinations
FLAGS=[["-r"],["-n"],["-y"],["--force"],["--all"],["--min-age","0"],["--min-age","abc"],["--min-age","-5"],["--on-conflict","skip"],["--on-conflict","zzz"],["--subfolders","year"],["--subfolders","bogus"],["--clean-empty"],["--find-duplicates"],["--set-aside"],["--suggest"],["--space"],["--archive-old"],["--history"],["--undo"],["--undo","nonsense"],["--restore","a.pdf"],["--doctor"],["--status"],["--snooze","1h"],["--snooze","x"],["--resume"],["--pause"],["--version"],["--watch","--interval","1"],["--interval","0"],["-s",""],["-s","/no/such"],["-v"],["--min-files","2"],["--bogus"],["-c","/no/such.json"]]
for i in range(80):
    home=tempfile.mkdtemp(); f=mkfolder(); n=count(f)
    args=["-s",f]+[a for fl in rnd.sample(FLAGS,rnd.randint(0,4)) for a in fl]
    if "--watch" in args or "--pause" in args: args=[a for a in args if a not in("--watch","--interval","1","0","--pause")]
    rc,o=run(args,home,timeout=60)
    if rc=="TIMEOUT" or "Traceback" in o: bad.append(f"C{i} {' '.join(args[2:])} rc={rc} {o[-150:]!r}")
    if count(f)<n: bad.append(f"C{i} {' '.join(args[2:])}: files lost {n}->{count(f)}")
print(f"seed {seed}: {runs} command runs, {len(bad)} problems")
for b in bad[:60]: print("  ",b[:230])
