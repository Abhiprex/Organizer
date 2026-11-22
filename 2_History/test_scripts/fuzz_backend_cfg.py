import sys,os,json,random,copy,tempfile,time
SRC=os.environ.get("SRC","/home/claude/pkg/Organizer_2.8.1/1_Project"); sys.path.insert(0,SRC)
import app_backend as ab, organizer
from pathlib import Path
seed=int(sys.argv[1]); rnd=random.Random(seed)
WRONG=[None,"text",5,-3,3.5,True,[],{},["a",1],{"x":1},[[]],10**30]
SHIP=json.load(open(SRC+"/organizer_config.json",encoding="utf-8-sig"))
def mutate(cfg):
    c=copy.deepcopy(cfg); how=rnd.choice(["drop","wrong","rule_wrong","rule_drop","dup","empty_rules","nest"]); keys=list(c.keys())
    if how=="drop": c.pop(rnd.choice(keys),None)
    elif how=="wrong": c[rnd.choice(keys)]=rnd.choice(WRONG)
    elif how=="rule_wrong" and isinstance(c.get("rules"),list) and c["rules"]:
        r=rnd.choice(c["rules"])
        if isinstance(r,dict): r[rnd.choice(["name","extensions","patterns","regex","dest","subfolders","min_size_mb","max_size_mb","enabled","custom","sub_rules"])]=rnd.choice(WRONG)
    elif how=="rule_drop" and isinstance(c.get("rules"),list) and c["rules"]:
        r=rnd.choice(c["rules"]); 
        if isinstance(r,dict): r.pop(rnd.choice(list(r.keys())),None)
    elif how=="dup" and isinstance(c.get("rules"),list): c["rules"]=c["rules"]*2
    elif how=="empty_rules": c["rules"]=rnd.choice([[],None,"x",{}])
    elif how=="nest":
        for k in ("folders","cleanup","unknown_extensions"):
            if isinstance(c.get(k),dict) and c[k]: c[k][rnd.choice(list(c[k].keys()))]=rnd.choice(WRONG)
    return c
bad=[]; n=0
for i in range(120):
    home=Path(tempfile.mkdtemp()); b=ab.Backend(home); c=mutate(SHIP)
    for _ in range(rnd.randint(0,2)): c=mutate(c)
    b.config_path.write_text(json.dumps(c),encoding="utf-8")
    f=Path(tempfile.mkdtemp()); (f/"a.pdf").write_text("1"); os.utime(f/"a.pdf",(time.time()-86400,)*2)
    calls=[("rule_rows",lambda:b.rule_rows()),("topics",lambda:b.get_topics()),("ignore",lambda:b.get_ignore()),("watch",lambda:b.get_watch()),("options",lambda:b.get_options()),("preset",lambda:b.current_preset()),("where",lambda:b.where_would_go("a.pdf")),("preview",lambda:b.run(f,dry_run=True,include_new=True)),("health",lambda:b.health_text()),("space",lambda:b.space_text(f)),("history",lambda:b.history(f))]
    for name,fn in calls:
        n+=1
        try: fn()
        except ab.BackendError: pass
        except Exception as e:
            diff=[k for k in set(c)|set(SHIP) if c.get(k)!=SHIP.get(k)]
            sub=[(k,c[k]) for k in diff if k in c and isinstance(c[k],dict)]
            bad.append(f"mut {i} {name}: {type(e).__name__}: {str(e)[:70]} | changed keys {diff} {str(sub)[:150]}")
    # a damaged file must be fixable with the reset button
    try: b.reset_damaged(); b.rule_rows(); n+=1
    except Exception as e: bad.append(f"mut {i} reset: {type(e).__name__}: {str(e)[:90]}")
    try: b.config_path.write_text(json.dumps(c),encoding="utf-8"); b.apply_preset("office"); b.rule_rows(); n+=1
    except Exception as e: bad.append(f"mut {i} apply_preset on damaged: {type(e).__name__}: {str(e)[:90]}")
print(f"seed {seed}: {n} app calls on damaged settings, {len(bad)} problems")
for x in bad[:10]: print("  ",x)
