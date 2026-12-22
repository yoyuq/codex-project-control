"""Conservative adapter. Only the host invokes the collaboration control plane."""
import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
from pathlib import Path
from contextlib import closing

PATTERN=r'[a-z0-9_./:-]{1,180}'
def check(b,m):
    if not b: raise ValueError(m)
def digest(v): return hashlib.sha256(v.encode()).hexdigest()
def init(db):
    db.row_factory=sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,parent TEXT,version TEXT,name TEXT UNIQUE,
       state TEXT,nonce TEXT,receipt TEXT);
    CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, id TEXT,state TEXT,detail TEXT);
    """)
    db.execute('PRAGMA synchronous=FULL')
    db.execute('BEGIN IMMEDIATE')
def event(db,i,s,d):
    db.execute('INSERT INTO audit(id,state,detail) VALUES(?,?,?)',(i,s,d))

def invoke(db,op,i,q):
    check(re.fullmatch(PATTERN,i) is not None,'invalid dispatch ID')
    r=db.execute('SELECT * FROM jobs WHERE id=?',(i,)).fetchone()
    if op=='reserve':
        parent,version=q['parent'],q['version']
        check(re.fullmatch(r'/root(?:/[a-z0-9_]+)*',parent) and re.fullmatch(r'[0-9a-f]{64}',version),'invalid parent or version')
        if not r:
            name='cpc_'+digest(parent+'\n'+i)[:24]
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,'reserved',NULL,NULL)",(i,parent,version,name))
            event(db,i,'reserved','durable before exposure')
            return {'state':'reserved','name':name,'spawn':False}
        check(r['parent']==parent and r['version']==version,'dispatch identity is immutable')
    check(r is not None,'unknown dispatch')
    state=r['state']; name=r['name']; canonical=r['parent']+'/'+name
    out={'id':i,'name':name,'canonical':canonical,'state':state,'spawn':False,'release':state=='complete'}
    def transition(s,d):
        db.execute('UPDATE jobs SET state=? WHERE id=?',(s,i)); event(db,i,s,d)
        out.update(state=s,release=s=='complete')
    if op=='offer' and state=='reserved':
        nonce=secrets.token_hex(24)
        db.execute('UPDATE jobs SET nonce=? WHERE id=?',(digest(nonce),i))
        transition('offered','one-time dispatch authorization burned before handoff')
        out.update(spawn=True,nonce=nonce,version=r['version'])
    elif op=='reconcile' and state in ('offered','quarantine','attached'):
        # Input on a trusted host-only bridge; inventory alone is not proof of origin.
        visible=q.get('inventory')=='available' and q.get('canonical')==canonical
        nonce=q.get('nonce')
        proof=(visible and q.get('sender')==canonical and q.get('version')==r['version']
               and isinstance(nonce,str) and hmac.compare_digest(digest(nonce),r['nonce']))
        if state in ('offered','quarantine'):
            if proof: transition('attached','host inventory and bound worker echo agree')
            elif state=='offered': transition('quarantine','acceptance unknown; no reoffer')
        out['proof_accepted']=bool(proof)
    elif op=='finish':
        nonce=q.get('nonce')
        check(state in ('attached','complete') and q.get('sender')==canonical and
              q.get('version')==r['version'] and isinstance(nonce,str) and
              hmac.compare_digest(digest(nonce),r['nonce']) and
              re.fullmatch(r'[0-9a-f]{64}',q.get('artifact','')),'unbound or retired receipt')
        if state=='complete':
            check(q['artifact']==r['receipt'],'completed artifact cannot change')
        else:
            db.execute('UPDATE jobs SET receipt=? WHERE id=?',(q['artifact'],i))
            transition('complete','matching final receipt')
    elif op=='retire' and state not in ('complete','retired'):
        transition('retired','logical revoke; never reoffer on this dispatch')
    return out

def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('db',type=Path);a.add_argument('op',choices=['reserve','offer','reconcile','finish','retire','status']);a.add_argument('id')
    p=a.parse_args()
    try:
        old=os.umask(0o077)
        try:
            with closing(sqlite3.connect(p.db,timeout=5)) as db, db:
                init(db)
                raw=sys.stdin.read(8193)
                check(len(raw)<=8192,'input too large')
                result=invoke(db,p.op,p.id,json.loads(raw) if raw.strip() else {})
        finally: os.umask(old)
        print(json.dumps(result,sort_keys=True),flush=True);return 0
    except (ValueError,TypeError,KeyError,AttributeError,OSError,sqlite3.Error) as e:
        print('dot-handoff: '+str(e),file=sys.stderr);return 2
if __name__=='__main__': raise SystemExit(main())
