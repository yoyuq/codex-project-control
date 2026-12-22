"""File transport for evidence-bounded semantic planning with independent review."""
import argparse, ast, hashlib, json, re, subprocess
from pathlib import Path, PurePosixPath

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode()).hexdigest()

def need(ok,msg):
    if not ok: raise ValueError(msg)

def strict_pairs(pairs):
    obj=dict(pairs)
    need(len(pairs)==len(obj),"duplicate JSON key")
    return obj

def read(name):
    with open(name,encoding="utf-8") as f:
        return json.load(f,object_pairs_hook=strict_pairs)

def git(repo,*args):
    return subprocess.check_output(["git","-C",repo,*args])

def bounded(text, limit=4000):
    return isinstance(text,str) and bool(text.strip()) and len(text)<=limit

def prepare(repo,pin,permissions,brief,acceptance):
    need(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}",pin),"full commit required")
    need(git(repo,"rev-parse",pin+"^{commit}").decode().strip()==pin,"not exact commit")
    need(bounded(brief) and bounded(acceptance),"invalid brief or acceptance")
    need({"prefixes"}<=set(permissions)<={"prefixes","budgets"} and isinstance(permissions["prefixes"],list)
         and 1<=len(permissions["prefixes"])<=12,"explicit source scope required")
    budgets=permissions.get("budgets",{})
    need(isinstance(budgets,dict) and set(budgets)<={"blob_bytes","context_bytes","files"}, "invalid budgets")
    blob_bytes,context_bytes,files=(budgets.get("blob_bytes",60000),budgets.get("context_bytes",180000),budgets.get("files",30))
    need(all(type(n) is int for n in (blob_bytes,context_bytes,files)) and
         1<=blob_bytes<=200000 and 1<=context_bytes<=600000 and 1<=files<=64,"budgets exceed allowed limits")
    prefixes=permissions["prefixes"]
    for p in prefixes:
        need(isinstance(p,str) and re.fullmatch(r"[A-Za-z0-9_/-]+",p)
             and not p.startswith("/") and PurePosixPath(p).as_posix()==p,"invalid scope")
    sources=[]
    for entry in git(repo,"ls-tree","-lr","-z",pin).split(b"\0"):
        if not entry: continue
        meta,raw=entry.split(b"\t",1)
        mode,kind,oid,n=meta.decode().split()
        path=raw.decode("utf8","replace")
        pp=PurePosixPath(path)
        if mode not in ("100644","100755") or kind!="blob" or not path.endswith(".py"): continue
        if not any(path.startswith(p + "/") for p in prefixes): continue
        if any(x.startswith(".") or x in {"docs","tests","test","examples","scripts","fixtures"}
               for x in pp.parts) or pp.name.startswith("test_") or pp.name.endswith("_test.py"): continue
        need(int(n)<=blob_bytes,"source exceeds cap; narrow authorized scope")
        body=git(repo,"cat-file","blob",oid).decode("utf8")
        parsed=ast.parse(body)
        lines=body.splitlines()
        anchors={}
        for node in [*parsed.body,*[v for cls in parsed.body if isinstance(cls,ast.ClassDef) for v in cls.body]]:
            if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef,ast.Import,ast.ImportFrom)):
                desc=node.name if hasattr(node,"name") else "import"
                row=dict(line=node.lineno,symbol=desc,text="\n".join(lines[node.lineno-1:node.end_lineno]))
                anchors[digest([path,oid,row])[:24]]=row
        sources.append(dict(path=path,blob=oid,anchors=anchors))
    need(1<=len(sources)<=files,"inspection scope empty or too large")
    request=dict(schema=1,commit=pin,permissions=permissions,brief=brief,acceptance=acceptance,sources=sources)
    need(len(json.dumps(request,ensure_ascii=False).encode())<=context_bytes,"context exceeds budget")
    return {"request_id":digest(request),**request}

def validate(repo,req,reply):
    clean=prepare(repo,req["commit"],req["permissions"],req["brief"],req["acceptance"])
    need(req==clean,"request/source changed")
    need(set(reply)=={"request_id","decision","changes","unresolved","handoff"},"reply fields")
    need(reply["request_id"]==req["request_id"],"wrong request")
    need(isinstance(reply["unresolved"],list) and len(reply["unresolved"])<=20 and
         all(bounded(t,600) for t in reply["unresolved"]),"unresolved list")
    needs={"single":1,"cross":2,"abstain":0}
    d=reply["decision"]
    need(d in needs and isinstance(reply["changes"],list) and len(reply["changes"])==needs[d],"decision/cardinality")
    need((d=="abstain")==bool(reply["unresolved"]),"must abstain on unknown")
    index={k:(src,a) for src in req["sources"] for k,a in src["anchors"].items()}
    assignments=[]
    for x in reply["changes"]:
        need(set(x)=={"anchor","reason"} and x["anchor"] in index and bounded(x["reason"],1000),"unverified change")
        src,anchor=index[x["anchor"]]
        role="owner-"+re.sub(r"[^A-Za-z0-9]+","-",src["path"]).strip("-")[:54]+"-"+digest(src["path"])[:8]
        assignments.append(dict(path=src["path"],role=role,line=anchor["line"],reason=x["reason"]))
    need(len({x["path"] for x in assignments})==len(assignments),"no duplicate production scopes")
    hand=reply["handoff"]
    if d=="cross":
        need(isinstance(hand,dict) and set(hand)=={"from_index","to_index","anchor","interface","acceptance"} and
             type(hand["from_index"]) is int and type(hand["to_index"]) is int and
             {hand["from_index"],hand["to_index"]}=={0,1},"handoff direction")
        need(hand["anchor"] in index and index[hand["anchor"]][0]["path"]==assignments[hand["to_index"]]["path"],
             "handoff evidence must anchor the consuming module")
        need(bounded(hand["interface"],1000) and bounded(hand["acceptance"],2000),"handoff content")
    else: need(hand is None,"unexpected handoff")
    return assignments

def gate(repo,req,reply,review):
    assignments=validate(repo,req,reply)
    need(set(review)=={"request_id","proposal_id","verdict","reason"} and
         review["request_id"]==req["request_id"] and review["proposal_id"]==digest(reply) and
         review["verdict"] in {"accept","block"} and bounded(review["reason"],2000),"unbound review")
    out=dict(status="blocked",request_id=req["request_id"],proposal_id=digest(reply),reason=review["reason"],plan=None)
    if review["verdict"]=="block" or reply["decision"]=="abstain": return out
    d=reply["decision"]
    hand=reply["handoff"]
    out.update(status="single_candidate" if d=="single" else "cross_candidate",
               plan={"assignments":assignments,
                     "handoff":None if hand is None else {
                      "from":assignments[hand["from_index"]]["role"],"to":assignments[hand["to_index"]]["role"],
                      "interface":hand["interface"],"acceptance":hand["acceptance"]}})
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=["prepare","validate","gate"])
    p.add_argument("--repo",required=True)
    for name in ("commit","permissions","brief","acceptance","request","reply","review"):
        p.add_argument("--"+name)
    a=p.parse_args()
    try:
        if a.mode=="prepare":
            out=prepare(a.repo,a.commit,read(a.permissions),Path(a.brief).read_text(),Path(a.acceptance).read_text())
        else:
            req,reply=read(a.request),read(a.reply)
            out=(dict(assignments=validate(a.repo,req,reply),proposal_id=digest(reply))
                 if a.mode=="validate" else gate(a.repo,req,reply,read(a.review)))
    except (TypeError,KeyError,ValueError,subprocess.CalledProcessError,AttributeError,OSError,SyntaxError) as e:
        p.exit(2,str(e)+"\n")
    print(json.dumps(out,ensure_ascii=False,indent=2))
    return 2 if out.get("status")=="blocked" else 0

if __name__=="__main__": raise SystemExit(main())
