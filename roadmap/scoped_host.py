"""Pinned read-only work offers over a trusted external host relay."""
from contextlib import closing
import argparse, json, re, secrets, sqlite3, subprocess, sys
from pathlib import Path
from .requirement_intake import encoded, gate_candidate, load_small, sha
from .semantic_plan import need
TAG=re.compile(r"[A-Za-z0-9_./:-]{1,128}\Z")
SOURCE="host-relay-observed-sender"
ATTEMPTS=2

def is_tag(value):
    return isinstance(value,str) and TAG.fullmatch(value) and ".." not in value

def plain(value,cap=2000):
    return isinstance(value,str) and bool(value.strip()) and len(value.encode())<=cap and all(c.isprintable() or c in "\r\n\t" for c in value)

def open_offer(task,ledger):
    inner=dict(schema="cpc.host-scope-work.v1",candidate_id=ledger["candidate_id"],card_id=task["id"],attempt=task["attempt"],scope=task["scope"],scope_digest=sha(task["scope"]),transport="external_host_relay_required",mode="repository_evidence_check_read_only",requirements={"brief":ledger["brief"],"report":"Confirm the cited committed anchor and describe the scope's role, uncertainty and test boundary.","read_source":"Read only the stated Git blob at the stated path. Do not run project code, load a plugin, read other files or use network."},write_admitted=False,dispatch_started=False)
    return dict(offer_id=sha(inner),**inner)

def audit(d,kind,**attrs):
    d["audit"].append(dict(sequence=len(d["audit"])+1,kind=kind,**attrs))

def write_state(conn,d):
    conn.execute("INSERT OR REPLACE INTO scope_state VALUES (1,?)",(encoded(d).decode(),))

def launch(a):
    repo,state=Path(a.repo).resolve(strict=True),Path(a.state).resolve()
    need(not state.is_relative_to(repo),"host handoff state must not be inside source")
    need(len(a.packet) in range(1,5),"host handoff needs one to four bound evidence pages")
    pages=[load_small(x) for x in a.packet]
    proposal,review=(load_small(x) for x in (a.proposal,a.review))
    g=gate_candidate(repo,pages,proposal,review)
    need(g["status"]=="reviewed_readonly_candidate" and proposal["decision"]=="cross","two independently reviewed candidate scopes required")
    d=dict(candidate_id=sha([g["request_id"],g["proposal_id"],g["review_id"],secrets.token_hex(16)]),review_id=g["review_id"],brief=pages[0]["brief"],cards={},audit=[],receipts={})
    for pos,a1 in enumerate(g["proposed_source_anchors"]):
        scope=dict(**a1,commit=pages[0]["commit"],permitted_action="inspect_pinned_blob_only",writable_paths=[])
        ident=sha([d["candidate_id"],pos,scope])[:24]
        task=dict(id=ident,scope=scope,attempt=1,status="offered_to_host",worker=None)
        d["cards"][ident]=task
        audit(d,"offer_created",card_id=ident,offer_id=open_offer(task,d)["offer_id"])
    state.mkdir()
    with closing(sqlite3.connect(state/"scope.db")) as conn, conn:
        conn.execute("CREATE TABLE scope_state (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        write_state(conn,d)
    return {"status":"awaiting_host_claims","cards":[open_offer(x,d) for x in d["cards"].values()],"write_admitted":False,"dispatch_started":False,"identity_source":SOURCE}

def inspect(d):
    return {"status":"all_host_observed_checks_reported" if all(x["status"]=="completed" for x in d["cards"].values()) else "host_checks_incomplete","candidate_id":d["candidate_id"],"review_id":d["review_id"],"cards":[{"card_id":x["id"],"offer_id":open_offer(x,d)["offer_id"],"attempt":x["attempt"],"state":x["status"],"worker":x["worker"],"scope":x["scope"],**({"result":x["result"]} if "result" in x else {})} for x in d["cards"].values()],"audit":d["audit"],"dispatch_started":False,"write_admitted":False,"identity_source":SOURCE,"product_authenticates_platform_identity":False}

def receive(a,d):
    blob=load_small(a.input)
    keys={"card_id","offer_id","scope_digest","kind","event_id","worker","content"}
    need(set(blob)==keys and all(is_tag(blob[k]) for k in ("card_id","offer_id","scope_digest","event_id","worker")),"malformed host receipt")
    task=d["cards"].get(blob["card_id"])
    need(task is not None,"unknown scope card")
    offer=open_offer(task,d)
    need(blob["offer_id"]==offer["offer_id"] and blob["scope_digest"]==offer["scope_digest"],"stale or foreign scope receipt")
    need(is_tag(a.observed_sender) and is_tag(a.observed_event) and a.observed_sender==blob["worker"] and a.observed_event==blob["event_id"],"host-observed sender or event is not linked to the receipt")
    need(blob["event_id"] not in d["receipts"],"duplicate external event")
    current=task["status"]
    kind,content=blob["kind"],blob["content"]
    if kind=="claim":
        need(current=="offered_to_host","scope already claimed, retired or completed")
        need(not any(c["worker"]==blob["worker"] and c["id"]!=task["id"] for c in d["cards"].values()),"two cards cannot use the same host worker identity")
        need(content=={},"claim is not a result")
        task.update(status="host_claimed",worker=a.observed_sender)
    elif kind=="result":
        need(current=="host_claimed" and task["worker"]==a.observed_sender,"no matching active host claim for result sender")
        need(isinstance(content,dict) and set(content)=={"confirmed","finding","observed_path","observed_blob","observed_line"} and type(content["confirmed"]) is bool and plain(content["finding"]) and content["observed_path"]==task["scope"]["path"] and content["observed_blob"]==task["scope"]["blob"] and type(content["observed_line"]) is int and content["observed_line"]==task["scope"]["line"],"result is not bound to the pinned path, blob and line")
        task.update(status="completed",result=content)
    elif kind=="uncertain":
        need(current in {"offered_to_host","host_claimed"} and (task["worker"] is None or task["worker"]==a.observed_sender),"uncertain receipt does not match active scope")
        need(isinstance(content,dict) and set(content)=={"reason"} and plain(content["reason"]),"missing uncertainty evidence")
        task.update(status="quarantined",worker=a.observed_sender)
    elif kind=="confirmed_end":
        need(current in {"host_claimed","quarantined"} and task["worker"]==a.observed_sender,"end receipt must come from matching claimed or quarantined scope")
        need(isinstance(content,dict) and set(content)=={"terminal_fact","reason"} and content["terminal_fact"] in {"ended_without_result","host_verified_never_started"} and plain(content["reason"]),"end receipt needs an observed terminal reason")
        task.update(status="retired_without_result")
    else:
        raise ValueError("unknown receipt kind")
    receipt=sha(blob)
    d["receipts"][blob["event_id"]]=dict(payload=blob,observed_sender=a.observed_sender,observed_event=a.observed_event,receipt_id=receipt)
    audit(d,"receipt_"+kind,card_id=task["id"],offer_id=offer["offer_id"],worker=task["worker"],receipt_id=receipt)
    return inspect(d)

def advance(a):
    dbpath=Path(a.state)/"scope.db"
    need(dbpath.is_file(),"host handoff state not found")
    with closing(sqlite3.connect(dbpath,timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT body FROM scope_state WHERE id=1").fetchone()
        need(row is not None,"invalid host handoff ledger")
        d=json.loads(row[0])
        if a.action=="host-work-status":
            return inspect(d)
        if a.action=="host-work-audit":
            return {**inspect(d),"receipts":d["receipts"]}
        if a.action=="host-work-export":
            return {"cards":[open_offer(t,d) for t in d["cards"].values() if t["status"]=="offered_to_host"],"write_admitted":False,"dispatch_started":False}
        if a.action=="host-work-receive":
            out=receive(a,d)
        else:
            task=d["cards"].get(a.card)
            need(task is not None and task["status"]=="retired_without_result" and task["attempt"]<ATTEMPTS,"no retired attempt with verified end evidence and replacement budget")
            previous=open_offer(task,d)["offer_id"]
            need(a.previous_offer==previous,"retired offer changed")
            task.update(attempt=task["attempt"]+1,status="offered_to_host",worker=None)
            out=open_offer(task,d)
            audit(d,"one_replacement_offer_created",card_id=task["id"],offer_id=out["offer_id"],retired_offer_id=previous)
        write_state(db,d)
        return out

def main():
    p=argparse.ArgumentParser(description=__doc__)
    modes=p.add_subparsers(dest="action",required=True)
    op=modes.add_parser("host-work-open")
    for name in ("repo","state","proposal","review"):
        op.add_argument("--"+name,required=True)
    op.add_argument("--packet",action="append",required=True)
    for action in ("status","audit","export","receive","replace"):
        op=modes.add_parser("host-work-"+action)
        op.add_argument("--state",required=True)
        if action=="receive":
            for name in ("input","observed-sender","observed-event"):
                op.add_argument("--"+name,required=True,help="Trusted local host must independently observe sender and event; never copy self-assertions as proof.")
        if action=="replace":
            op.add_argument("--card",required=True)
            op.add_argument("--previous-offer",required=True)
    a=p.parse_args()
    try:
        output=launch(a) if a.action=="host-work-open" else advance(a)
        sys.stdout.buffer.write(encoded(output)+b"\n")
        return 0
    except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,subprocess.SubprocessError,RecursionError) as e:
        p.exit(2,f"CPC host handoff rejected: {e}\n")
