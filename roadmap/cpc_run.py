"""Reviewed semantic plans → guarded persistent workers → checked module snapshot."""
from contextlib import closing
import argparse, hashlib, html, json, os, re, shutil, sqlite3, subprocess, sys, tempfile, time
from pathlib import Path
from .feature_execute import decide
from .feature_plan import verify_stages
from .semantic_plan import gate, git, need, read, digest

def save(p,d):
    p.write_text(json.dumps(d,ensure_ascii=False,sort_keys=True,indent=2)+"\n",encoding="utf8")

def reviewed(repo, files):
    req,reply,review=(read(x) for x in files)
    out=gate(str(repo),req,reply,review)
    need(out["plan"] is not None,"independent semantic Gate blocked")
    return req,out

def convert(root, req, outcome):
    h=outcome["plan"]["handoff"]
    assignments={a["role"]:a for a in outcome["plan"]["assignments"]}
    need(outcome["status"]=="cross_candidate" and set(assignments)=={h["from"],h["to"]},
         "entry presently needs one cross-module handoff")
    pin=git(str(root),"rev-parse","HEAD").decode().strip()
    need(pin==req["commit"],"base checkout and frozen semantic review mismatch")
    cards=[]
    for n,role in enumerate((h["from"],h["to"]),1):
        a=assignments[role]
        a_path=a["path"]
        blob=git(str(root),"rev-parse",pin+":"+a_path).decode().strip()
        cards.append(dict(role=role,stage=n,allow_write=[a_path],depends_on=None if n==1 else h["from"],
                          evidence=[dict(blob=blob,path=a_path,line=a["line"],reason=a["reason"])]))
    return dict(source_commit=pin,status="admitted_proposal_not_executed",plan_id=outcome["proposal_id"],cards=cards,handoff=h)

def audit(state):
    with closing(sqlite3.connect(state/"scheduler.db",timeout=10)) as db, db:
        db.row_factory=sqlite3.Row
        return [dict(r) for r in db.execute("SELECT * FROM audit ORDER BY seq")]

def waitfor(f,seconds=20):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        if f():return
        time.sleep(.025)
    raise ValueError("timed out awaiting observed worker phase")

def publisher(state, root, admitted, result, scopes):
    jobs=result["jobs"]
    provider,consumer=(json.loads(jobs[k]["result"]) for k in ("provider","consumer"))
    head=consumer["commit"]
    for k in ("acceptance","legacy-final"):
        need(jobs[k]["status"]=="passed" and json.loads(jobs[k]["result"])["commit"]==head,"final tests mismatch")
    final=Path(consumer["checkout"])
    stages=verify_stages(final,admitted,provider["commit"],head)
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=state) as td:
        td=Path(td); output=td/"snapshot"
        cmd=[sys.executable,"-B","-m","roadmap.organize"]
        def checked(argv):
            x=subprocess.run(argv,check=True,capture_output=True,text=True)
            return x.stdout
        checked(cmd+["sync",str(final),str(td/"org.db")]+[v for p in scopes for v in ("--scope",p)])
        checked(cmd+["export",str(final),str(td/"org.db"),str(output),"--module-archives"])
        org=read(output/"organization.json")
        need(org["source_commit"]==head,"mixed snapshot")
        m_by_path={}
        for mid,m in org["modules"].items():
            for p in m["paths"]:
                m_by_path.setdefault(p,[]).append((mid,m))
        ids=[]
        for i,c in enumerate(admitted["cards"]):
            p=c["allow_write"][0]
            choices=m_by_path.get(p,[])
            need(len(choices)==1,"scope not uniquely represented in current organizer")
            mid,m=choices[0]
            ids.append((mid,m))
            dest=output/"modules"/(mid+".json")
            d=read(dest)
            need(d["source_commit"]==head and d["event_count"]==org["event_count"],"archive differs from organization commit/event")
            d["feature_handoff"]={"role":c["role"],"scanner_role":m["role"],
                 "direction":"provider" if i==0 else "consumer",
                 "final_commit":head,"interface":admitted["handoff"]["interface"],
                 "source_analysis":"semantic_reviewed_and_functionally_tested_not_inferred_direct_import"}
            save(dest,d)
        for f in (output/"modules").glob("*.json"):
            d=read(f)
            need(d["source_commit"]==head and d["event_count"]==org["event_count"],"mixed module")
        a,b=(html.escape(c["allow_write"][0]) for c in admitted["cards"])
        arole,brole=(html.escape(c["role"]) for c in admitted["cards"])
        (output/"feature.svg").write_text(f"""<svg xmlns="http://www.w3.org/2000/svg" width="950" height="200" data-source-commit="{head}"><rect width="100%" height="100%" fill="#f4f7fc"/><g fill="#152540" font-family="sans-serif"><text x="32" y="44" font-size="24">Reviewed feature handoff</text><text x="32" y="81" font-size="18">{a}</text><text x="490" y="81" font-size="18">{b}</text><text x="32" y="108">{arole}</text><text x="490" y="108">{brole}</text><text x="355" y="84">→ API →</text><text x="32" y="159">Tested semantic contract, not a claim of direct import or full-repository acceptance.</text></g></svg>""")
        manifest={"source_commit":head,"event_count":org["event_count"],"stage_checks":stages,
                  "handoff":admitted["handoff"],"modules":len(org["modules"]),
                  "files":{f.relative_to(output).as_posix():hashlib.sha256(f.read_bytes()).hexdigest()
                           for f in sorted(output.rglob("*")) if f.is_file()}}
        save(output/"product-snapshot.json",manifest)
        need(not (state/"publication").exists(),"publication exists")
        output.rename(state/"publication")
    return manifest

def run(config,state):
    base=Path(config).resolve().parent
    def resolve(p): return (base/p).resolve(strict=True)
    cfg=read(config)
    need(set(cfg)<={"backend","source","reviewed","patches","acceptance","python","legacy_targets","scope","revision"},
         "unknown configuration field")
    cap=decide(cfg["backend"])
    if cfg["backend"]!="local-subprocess":
        print(json.dumps(cap))
        return 69 if cfg["backend"]=="dot-native" else 76
    source=resolve(cfg["source"])
    req,out=reviewed(source,[resolve(p) for p in cfg["reviewed"]])
    admitted=convert(source,req,out)
    commit=admitted["source_commit"]
    need(set(cfg["patches"])=={"provider","consumer"},"exact two patch inputs required")
    revision=cfg.get("revision")
    if revision:
        need(set(revision)=={"source","reviewed","patch"},"invalid revision fields")
        rr,ro=reviewed(resolve(revision["source"]),[resolve(p) for p in revision["reviewed"]])
        need(ro["status"]=="single_candidate" and [x["path"] for x in ro["plan"]["assignments"]]==admitted["cards"][1]["allow_write"],
             "revision targets a different module or changes the handoff")
        need(git(str(resolve(revision["source"])),"rev-parse","HEAD").decode().strip()==rr["commit"],
             "revision freeze moved")
        # Revision semantics are independently reviewed; the shared handoff stays the approved original.
    state=Path(state).resolve()
    need(not state.is_relative_to(source) and not source.is_relative_to(state),"state overlaps source")
    state.mkdir()
    work=state/"runtime"
    patches=state/"patches"
    patches.mkdir()
    def admit_patch(f):
        b=resolve(f).read_bytes()
        need(len(b)<2_000_000,"patch too large")
        h=hashlib.sha256(b).hexdigest()
        (patches/(h+".patch")).write_bytes(b)
        return h
    v1={k:admit_patch(v) for k,v in cfg["patches"].items()}
    v2=dict(v1)
    if revision:v2["consumer"]=admit_patch(revision["patch"])
    save(state/"admitted.json",admitted)
    def catalog(patches,tag):
        htag=digest(admitted["handoff"])
        def job(id,op,deps,patch=None,paths=None,contract=htag):
            return dict(id=id,op=op,deps=deps,patch=patch,paths=paths or [],contract=contract)
        return dict(jobs=[
          job("provider","patch",[],patches["provider"],admitted["cards"][0]["allow_write"]),
          job("consumer","patch",["provider"],patches["consumer"],admitted["cards"][1]["allow_write"],contract=tag),
          job("legacy-independent","legacy",[],contract="independent-upstream"),
          job("acceptance","acceptance",["consumer"],contract=tag),
          job("legacy-final","legacy",["consumer"],contract=tag)])
    save(state/"v1.json",catalog(v1,"v1-"+admitted["plan_id"]))
    if revision:
        save(state/"v2.json",catalog(v2,"v2-"+ro["proposal_id"]))
        barriers=state/"v1-barriers";barriers.mkdir()
        for n in ("provider","legacy-independent"):
            (barriers/n).touch()
    def call(version,stop=False,blocking=True):
        args=[sys.executable,"-B","-m","roadmap.feature_scheduler",str(source),str(state/(version+".json")),str(work),
              "--patches",str(patches),"--python",os.path.abspath(base/cfg["python"]),"--acceptance",str(resolve(cfg["acceptance"])),
              "--parallel","4","--timeout","40","--guard-writes","--admitted",str(state/"admitted.json")]
        for target in cfg["legacy_targets"]: args.extend(("--legacy-target",target))
        if revision and version=="v1": args.extend(("--barriers",str(barriers)))
        if stop: args.append("--stop-after-launch")
        proc=subprocess.Popen(args,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        return proc
    def collect(proc,label):
        stdout,stderr=proc.communicate(timeout=130)
        (state/(label+".stdout")).write_text(stdout);(state/(label+".stderr")).write_text(stderr)
        return proc.returncode,stdout
    if revision:
        rc,_=collect(call("v1",stop=True),"v1-first")
        need(rc==75,"first launch failed")
        rc,_=collect(call("v1",stop=True),"v1-second")
        need(rc==75,"consumer launch failed")
        old=next(x["ticket"] for x in audit(work) if x["job"]=="consumer" and x["kind"]=="launch")
        waitfor(lambda:(work/old/"started").exists())
        need(not (work/old/"receipt.json").exists(),"old worker already finished before revision")
        proc=call("v2")
        waitfor(lambda:proc.poll() is not None or len([x for x in audit(work) if x["job"]=="consumer" and x["kind"]=="launch"])==2)
        need(proc.poll() is None,"revision exited before issuing new consumer")
        (barriers/"consumer").touch()
        rc,stdout=collect(proc,"v2-final")
        ev=audit(work)
        save(state/"audit.json",ev)
        need((work/old/"receipt.json").exists() and any(x["kind"]=="ignored_stale_ticket" and x["ticket"]==old for x in ev),
             "old result was not observed and rejected")
    else:
        rc,stdout=collect(call("v1"),"v1-final")
        save(state/"audit.json",audit(work))
    if rc!=0:
        print(stdout)
        return rc
    result=json.loads(stdout)
    manifest=publisher(state,source,admitted,result,cfg["scope"])
    print(json.dumps({"status":"passed","execution":cap["backend"],"source_commit":manifest["source_commit"],
                      "modules":manifest["modules"],"publication":"publication/product-snapshot.json"},indent=2))
    return 0

def main():
    # One command surface for packet generation, checking and execution.
    if len(sys.argv)>1 and sys.argv[1].startswith("implementation-"):
        from .implementation_handoff import main as implementation_main
        return implementation_main(sys.argv[1:])
    if len(sys.argv)>1 and sys.argv[1]=="wide-scan":
        from .wide_scan import main as wide_main
        return wide_main(sys.argv[2:])
    if len(sys.argv)>1 and sys.argv[1].startswith("host-work-"):
        from .scoped_host import main as scoped_host_main
        return scoped_host_main()
    if len(sys.argv)>1 and sys.argv[1].startswith("intake-revision-"):
        from .requirement_revision import main as revision_main
        return revision_main()
    if len(sys.argv)>1 and sys.argv[1] in {"intake","intake-check","intake-gate"}:
        from .requirement_intake import main as intake_main
        return intake_main()
    if len(sys.argv)>1 and sys.argv[1] in {"prepare","validate","gate"}:
        from .semantic_plan import main as semantic_main
        return semantic_main()
    if len(sys.argv)==3 and sys.argv[1]=="capabilities":
        print(json.dumps(decide(sys.argv[2]),indent=2))
        return 0
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=["run"])
    p.add_argument("--config",required=True)
    p.add_argument("--state",required=True)
    a=p.parse_args()
    try:return run(a.config,a.state)
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as e:
        p.exit(2,f"CPC rejected: {e}\n")
if __name__=="__main__":raise SystemExit(main())
