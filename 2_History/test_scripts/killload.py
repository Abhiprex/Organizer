import os,sys,subprocess,time,tempfile,shutil,random
PK=os.environ["PK"]; ENV={**os.environ,"HOME":"/tmp/nbhome"}
bad=[]; rnd=random.Random(int(os.environ.get("KSEED","7"))); n=0; N=1000
def cnt(p): return sum(1 for d,ds,fs in os.walk(p) for x in fs)
for i in range(10):
    p=tempfile.mkdtemp()
    for j in range(N): open(f"{p}/k{j}.pdf","w").write(str(j%97))
    pr=subprocess.Popen([sys.executable,"organizer.py","-s",p,"-y","--min-age","0"],cwd=PK,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=ENV)
    time.sleep(rnd.uniform(0.3,1.6)); pr.kill(); pr.wait()
    moved=N-len([f for f in os.listdir(p) if f.endswith(".pdf")])
    if i%2==0:
        subprocess.run([sys.executable,"organizer.py","-s",p,"-y","--undo"],cwd=PK,capture_output=True,env=ENV,timeout=100)
        back=len([f for f in os.listdir(p) if f.endswith(".pdf")])
        if back!=N or cnt(p)!=N: bad.append(f"cycle {i} undo: moved {moved}, back {back}/{N}")
    else:
        subprocess.run([sys.executable,"organizer.py","-s",p,"-y","--min-age","0"],cwd=PK,capture_output=True,env=ENV,timeout=100)
        loose=len([f for f in os.listdir(p) if f.endswith(".pdf")])
        if loose!=0 or cnt(p)!=N: bad.append(f"cycle {i} rerun: moved {moved}, loose {loose}, total {cnt(p)}")
    n+=1; shutil.rmtree(p,ignore_errors=True)
print(f"hard-kill cycles: {n}, problems: {len(bad)}")
for b in bad[:6]: print(" ",b)
