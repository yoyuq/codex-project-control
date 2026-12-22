"""Evidence-led read-only organization of an approved Python Git scope."""
import argparse
import ast
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time

SCHEMA=1
CAPACITY=2
LEASE_SECONDS=1200
MAX_BYTES=262144
MAX_PATHS=1000
HEX=re.compile(r'[a-f0-9]{40}(?:[a-f0-9]{24})?\Z')
DENY={'broker','live','trading','credentials','secrets','config','.github','.env','notify','deployment','deploy','payments','wallet','keys','private','auth'}

def require(ok,msg):
    if not ok:
        raise ValueError(msg)

def canonical(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()

def fingerprint(x):
    return hashlib.sha256(x if isinstance(x,bytes) else canonical(x)).hexdigest()

def short(x):
    return fingerprint(x)[:16]

def slug(x):
    # Hash guards case/sanitization collisions. Names remain labels, not commands.
    return re.sub('[^a-z0-9]+','-',x.lower()).strip('-')[:36]+'-'+short(x)[:8]

def safe(p):
    pos=PurePosixPath(p)
    return (bool(pos.parts) and pos.as_posix()==p and not pos.is_absolute()
            and all(re.fullmatch(r'[A-Za-z0-9_.-]+',v) and v not in ('.','..')
                    and not v.startswith('.') and not (set(re.split(r'[_.-]',v.lower())) & DENY) for v in pos.parts))

def path_match(p,scopes):
    return any(p==s or p.startswith(s+'/') for s in scopes)

def git(root,*args):
    e={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'HOME':'/nonexistent','GIT_CONFIG_NOSYSTEM':'1',
       'GIT_CONFIG_GLOBAL':'/dev/null','GIT_NO_REPLACE_OBJECTS':'1','GIT_OPTIONAL_LOCKS':'0','GIT_ALLOW_PROTOCOL':'file'}
    p=subprocess.run(['git','--no-optional-locks','-c','core.fsmonitor=false','-C',str(root),*args],env=e,
                     capture_output=True,check=False,timeout=15)
    require(p.returncode==0,'local Git evidence unavailable')
    return p.stdout

def head(root):
    p=git(root,'rev-parse','HEAD').decode().strip()
    require(HEX.fullmatch(p) and Path(git(root,'rev-parse','--show-toplevel').decode().strip())==root,'use a committed Git root')
    return p

def blocked_python_identity(path,root):
    # Only path metadata from scoped Git ls-tree is handled; do not open a
    # protected blob, even if a packaging declaration mentions its name.
    parts=list(PurePosixPath(path).with_suffix("").parts)
    if root not in (None,"."):
        stem=list(PurePosixPath(root).parts)
        if parts[:len(stem)]==stem:
            parts=parts[len(stem):]
    elif root is None and parts and parts[0]=="src":
        parts=parts[1:]
    if parts and parts[-1]=="__init__":
        parts=parts[:-1]
    return ".".join(parts) if all(re.fullmatch(r"[A-Za-z_]\w*",x) for x in parts) else None


def scan(root,scopes,declarations=None,artifacts=None):
    return _scan(root,scopes,declarations,artifacts)


def _scan(root,scopes,declarations=None,artifacts=None,*,prepared=None):
    # A prepared inventory is trusted same-process data from wide_scan.collect,
    # not a public API capability or caller-supplied JSON.
    if prepared is None:
        require(scopes and len(scopes)==len(set(scopes)) and all(safe(s) for s in scopes),'explicit unique safe scopes required')
    if declarations:
        from . import organization_declarations as decl
        require(declarations==decl.PROFILE,"unrecognized declaration profile")
    if artifacts:
        from . import organization_artifacts as art
        require(artifacts==art.PROFILE,"unrecognized artifact profile")
    blocked=()
    if prepared is None:
        git_read=git
        commit=head(root)
        inventory=[]
        for item in git(root,'ls-tree','-r','-z','--full-tree',commit).split(b'\0'):
            if not item:continue
            meta,raw=item.split(b'\t',1); p=raw.decode('utf8','surrogateescape')
            mode,fkind,oid=meta.decode().split()
            if (p.endswith('.py') or p in {'pyproject.toml','setup.cfg'} or declarations and PurePosixPath(p).name=='manifest.json' or artifacts and p.endswith('.js')) and path_match(p,scopes):
                inventory.append((p,mode,fkind,oid))
        require(len(inventory)<=MAX_PATHS,'source scope exceeds 1000 paths; split it')
        require(all(any(path_match(p,[s]) for p,_,_,_ in inventory) for s in scopes),'a scope contains no tracked source')
        blocked=tuple(p for p,_,_,_ in inventory if p.endswith(".py") and not safe(p))
    else:
        from .requirement_intake import local_git
        from .wide_scan import Inventory, METADATA, MAX_FILES, MAX_BYTES as MAX_WIDE_BYTES
        git_read=local_git
        require(type(prepared) is Inventory and not scopes and not declarations and not artifacts,
                'invalid internally prepared scope')
        commit=local_git(root,'rev-parse','HEAD').decode().strip()
        require(prepared.commit==commit and HEX.fullmatch(commit) and
                Path(local_git(root,'rev-parse','--show-toplevel').decode().strip())==root,
                'prepared scope Git pin mismatch')
        inventory=prepared.rows
        require(0<len(inventory)<=MAX_FILES and len(inventory)==len(prepared.sizes) and
                set(prepared.sizes)=={p for p,_,_,_ in inventory} and sum(prepared.sizes.values())<=MAX_WIDE_BYTES and
                all(safe(p) and (p.endswith('.py') or p in METADATA) and mode in {'100644','100755'} and
                    kind=='blob' and HEX.fullmatch(oid) and type(prepared.sizes[p]) is int and
                    0<=prepared.sizes[p]<=(65536 if p in METADATA else MAX_BYTES)
                    for p,mode,kind,oid in inventory),'invalid prepared Git blob inventory')
        blocked=prepared.blocked_python
    docs={}; unknown=[]; module_paths=defaultdict(list); domain_members=defaultdict(set)
    manifests={}; scripts=[]; packaging=[]
    from . import organization_packaging as package_roots
    root_metadata={'setup.py','setup.cfg','pyproject.toml'}
    inputs=[]
    roots=[]
    root_uncertain=False
    for p,mode,fkind,oid in sorted(inventory,key=lambda row:(row[0] not in root_metadata,row[0].endswith('.py'),row)):
        if not safe(p) or mode not in {'100644','100755'} or fkind!='blob':
            unknown.append({'path':p,'reason':'protected_or_non_regular_source'})
            root_uncertain |= p in root_metadata
            continue
        require(HEX.fullmatch(oid),'invalid Git blob')
        blob_size=prepared.sizes[p] if prepared is not None else int(git(root,'cat-file','-s',oid))
        if blob_size>MAX_BYTES:
            unknown.append({'path':p,'reason':'blob_too_large'})
            root_uncertain |= p in root_metadata
            continue
        if p in root_metadata and blob_size>65536:
            unknown.append({'path':p,'blob':oid,'reason':'packaging_metadata_too_large'})
            if p=='pyproject.toml':
                # The same refusal affects two consumers; retain the entry-point compatibility reason.
                unknown.append({'path':p,'blob':oid,'reason':'entrypoint_metadata_too_large'})
            root_uncertain=True
            continue
        data=git_read(root,'cat-file','blob',oid)
        if prepared is not None:
            require(len(data)==blob_size,'prepared Git blob length mismatch')
        if p in root_metadata:
            try:
                value=package_roots.declared(p,data)
                if value is not None:
                    roots.append((package_roots.valid(value),p,oid))
            except (ValueError,TypeError,AttributeError,RecursionError,SyntaxError,UnicodeError,package_roots.configparser.Error):
                root_uncertain=True
                unknown.append({'path':p,'blob':oid,'reason':'package_root_declaration_unresolved'})
        if p=='setup.cfg':
            unknown.append({'path':p,'blob':oid,'reason':'entrypoint_ini_format_unsupported'});continue
        if p=='pyproject.toml':
            packaging.append((p,oid,data));continue
        inputs.append((p,oid,data))
    declared_roots={r for r,_,_ in roots}
    if len(declared_roots)>1:
        root_uncertain=True
        unknown.extend({'path':p,'blob':oid,'reason':'conflicting_package_root'} for _,p,oid in roots)
    package_root=next(iter(declared_roots)) if len(declared_roots)==1 and not root_uncertain else None
    if package_root not in (None,'.') and not any(
        p.startswith(package_root+'/') and p.endswith('/__init__.py') for p,_,_ in inputs):
        unknown.extend({'path':p,'blob':oid,'reason':'package_root_not_in_approved_sources'} for _,p,oid in roots)
        root_uncertain=True
        package_root=None
    for p,oid,data in inputs:
        if p.endswith('.js'):
            try:
                scripts.append({'path':p,'blob':oid,'raw':data.decode('utf-8')})
            except UnicodeError:
                unknown.append({'path':p,'blob':oid,'reason':'artifact_script_unparseable'})
            continue
        if not p.endswith('.py'):
            try:m=decl.manifest(p,oid,data)
            except (ValueError,TypeError,IndexError,RecursionError,UnicodeError):
                unknown.append({'path':p,'blob':oid,'reason':'manifest_rejected'});continue
            group=m['directory']; domain=group.split('/')[0]
            mid=slug(group); key='domain-'+slug(domain)
            d={'path':p,'blob':oid,'module':mid,'domain':key,'label':group,'domain_label':domain}
            manifests[group]=m
            docs[p]=d;module_paths[mid].append(p);domain_members[key].add(mid)
            continue
        try:t=ast.parse(data,filename=p)
        except (ValueError,RecursionError,SyntaxError,UnicodeError):
            unknown.append({'path':p,'blob':oid,'reason':'unparseable_source'});continue
        parts=list(PurePosixPath(p).with_suffix('').parts)
        if package_root not in (None,'.') and p.startswith(package_root+'/'):
            parts=parts[len(package_root.split('/')):]
        elif package_root is None and not root_uncertain and parts[0]=='src' and len(parts)>1:
            parts.pop(0)
        is_pkg=parts[-1]=='__init__'
        pkgparts=parts[:-1]
        pyname='.'.join(pkgparts if is_pkg else parts)
        if not pyname:
            unknown.append({'path':p,'blob':oid,'reason':'root_package_identity_unknown'});continue
        domain=pkgparts[0] if pkgparts else '(root)'
        # One-file modules at first-package depth; deeper siblings share the subpackage.
        parent=PurePosixPath(p).parent
        declared_group=next((m for m in (str(parent),*(str(q) for q in parent.parents)) if m in manifests),None)
        group=declared_group.split('/') if declared_group else (pkgparts[:2] if len(pkgparts)>=2 else (pkgparts if is_pkg else parts))
        mid=slug('/'.join(group))
        key='domain-'+slug(domain)
        d={'path':p,'blob':oid,'tree':t,'is_pkg':is_pkg,'name':pyname,'module':mid,
           'domain':key,'label':'/'.join(group),'domain_label':domain}
        docs[p]=d;module_paths[mid].append(p);domain_members[key].add(mid)
    require(docs,'nothing safe to scan')
    names=defaultdict(list)
    python_docs=[v for v in docs.values() if 'tree' in v]
    for v in python_docs:names[v['name']].append(v)
    modules={mid:{'id':mid,'label':docs[paths[0]]['label'],'domain':docs[paths[0]]['domain'],
                  'domain_label':docs[paths[0]]['domain_label'],'role':'owner-'+mid,'paths':sorted(paths),
                  'rationale':{'package_path':3,'same_nested_package':2 if len(paths)>1 else 0}}
             for mid,paths in sorted(module_paths.items())}
    evidence=defaultdict(list)
    def visible(d,name=None):
        if name is None:
            return {'path':d['path'],'line':d['tree'].body[0].lineno if d['tree'].body else 1,'blob':d['blob']}
        hits=[]
        for st in d['tree'].body:
            found=set()
            if isinstance(st,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                found.add(st.name)
            elif isinstance(st,(ast.Import,ast.ImportFrom)):
                found.update(a.asname or a.name.split('.')[0] for a in st.names if a.name!='*')
            elif isinstance(st,(ast.Assign,ast.AnnAssign)):
                found.update(n.id for n in (st.targets if isinstance(st,ast.Assign) else [st.target]) if isinstance(n,ast.Name))
            if name in found:hits.append(st.lineno)
        return {'path':d['path'],'line':hits[0],'blob':d['blob']} if len(hits)==1 else None
    def link(d,n,symbol,target,member=None):
        if len(names.get(target,[]))!=1:
            # External imports are not pseudocontracts; ambiguous tracked names stay unknown.
            if len(names.get(target,[]))>1 or target.split('.')[0] in {v['name'].split('.')[0] for v in python_docs}:
                unknown.append(dict(path=d['path'],blob=d['blob'],line=n.lineno,reason='unresolved_or_ambiguous_internal_import',symbol=target))
            return
        dest=names[target][0]
        provider_anchor=visible(dest,member)
        if provider_anchor is None:
            unknown.append(dict(path=d['path'],blob=d['blob'],line=n.lineno,reason='unresolved_provider_symbol',symbol=member))
            return
        if d['module']==dest['module']:return
        occurrence={'consumer':{'path':d['path'],'line':n.lineno,'blob':d['blob']},
                    'provider':provider_anchor,'symbol':symbol,'kind':'direct_import' if member is None else 'direct_symbol_import'}
        evidence[d['module'],dest['module']].append(occurrence)
    for d in python_docs:
        top={id(n) for n in d['tree'].body}
        for n in ast.walk(d['tree']):
            if isinstance(n,(ast.Import,ast.ImportFrom)):
                if id(n) not in top:
                    unknown.append(dict(path=d['path'],blob=d['blob'],line=n.lineno,reason='guarded_or_lazy_import'));continue
                if isinstance(n,ast.Import):
                    for a in n.names:link(d,n,a.name,a.name)
                else:
                    base=n.module or ''
                    if n.level:
                        try:
                            base=importlib.util.resolve_name('.'*n.level+base,d['name'] if d['is_pkg'] else d['name'].rpartition('.')[0])
                        except ImportError:
                            unknown.append(dict(path=d['path'],blob=d['blob'],line=n.lineno,reason='invalid_relative_import'));continue
                    for a in n.names:
                        if a.name=='*':
                            unknown.append(dict(path=d['path'],blob=d['blob'],line=n.lineno,reason='wildcard_import'));continue
                        child=f'{base}.{a.name}'
                        link(d,n,a.name,child if child in names else base,None if child in names else a.name)
            elif isinstance(n,ast.Call) and (isinstance(n.func,ast.Name) and n.func.id in {'__import__','eval','exec'}
                     or isinstance(n.func,ast.Attribute) and n.func.attr in {'import_module','exec_module','load_entry_point'}):
                unknown.append(dict(path=d['path'],blob=d['blob'],line=n.lineno,reason='dynamic_boundary'))
    contracts={}
    for (a,b),es in sorted(evidence.items()):
        es=sorted(es,key=lambda z:(z['consumer']['path'],z['consumer']['line'],z['symbol'],z['provider']['path']))
        cid=short(['handoff',a,b]); weight=4+min(4,len(es))+(2 if modules[a]['domain']!=modules[b]['domain'] else 0)
        proto={'contract_id':cid,'sender_role':modules[b]['role'],'receiver_role':modules[a]['role'],
               'consumer':a,'provider':b,'cross_domain':modules[a]['domain']!=modules[b]['domain'],'weight':weight,
               'weight_basis':{'direct_git_import':4,'occurrences_capped_at_four':min(4,len(es)), 'cross_package_coordination':2 if modules[a]['domain']!=modules[b]['domain'] else 0},
               'input':'consumer source import and exact Git blob/line anchors',
               'output':'provider location and independently reviewed import interface; not a runtime or type compatibility guarantee',
               'acceptance':'both roles return verified/no evidence found with exact issued anchors; only both verified promote source review',
               'deadline_seconds':LEASE_SECONDS,'escalation':'owner_review_required', 'signing':'ed25519-host-enrolled-role',
               'evidence':es}
        if declarations: proto['relation_kind']='source_import'
        proto['fingerprint']=fingerprint(proto)
        contracts[cid]=proto
    from . import organization_dynamic as dynamic
    extra, diagnostics=dynamic.add_relations(python_docs,names,modules,fingerprint,short,LEASE_SECONDS)
    require(not (set(extra)&set(contracts)),'duplicate dynamic relation identity')
    contracts.update(extra);unknown.extend(diagnostics)
    from . import organization_entrypoints as entrypoints
    declared, diagnostics=entrypoints.add_relations(python_docs,names,modules,packaging,fingerprint,short,LEASE_SECONDS,
        blocked_modules={module for p in blocked
                         for module in [blocked_python_identity(p,package_root)] if module})
    require(not (set(declared)&set(contracts)),'duplicate packaging entrypoint identity')
    contracts.update(declared);unknown.extend(diagnostics)
    layer={}
    if declarations:
        extra, diagnostics, route_profile=decl.add_relations(manifests,docs,modules,fingerprint,short)
        require(not (set(extra)&set(contracts)),'duplicate relation identity')
        contracts.update(extra);unknown.extend(diagnostics)
        layer={'declaration_profile':declarations,'route_profile':route_profile,'scanned_manifests':len(manifests)}
    if artifacts:
        layer['artifact_profile']=artifacts
        layer['scanned_javascript']=len(scripts)
        for hit,issue in art.links(python_docs,scripts):
            if issue:
                unknown.append(issue)
                continue
            producer,script,path,provider_line,consumer_line,mount_line=hit
            source=PurePosixPath(script['path'])
            mid=slug('javascript:'+str(source.parent))
            domain='domain-'+slug('javascript:'+source.parts[0])
            label='JavaScript / '+str(source.parent)
            m=modules.setdefault(mid,{'id':mid,'label':label,'domain':domain,
                'domain_label':'JavaScript / '+source.parts[0],'role':'owner-'+mid,
                'paths':[],'rationale':{'published_artifact_path':1}})
            m['paths']=sorted(set(m['paths'])|{script['path']})
            domain_members[domain].add(mid)
            cid=short(['generated_http_json',mid,producer['module'],path])
            row={'provider':art.anchor(producer,provider_line),'consumer':art.anchor(script,consumer_line),'symbol':path}
            contract=contracts.setdefault(cid,{'contract_id':cid,'consumer':mid,'provider':producer['module'],
                'receiver_role':m['role'],'sender_role':modules[producer['module']]['role'],
                'relation_kind':'generated_http_json','cross_domain':True,'weight':5,
                'weight_basis':{'source_anchored_artifact':5},'input':'generated output-relative JSON path',
                'output':'matching static browser GET under a source-declared template mount, not runtime delivery',
                'acceptance':'prototype evidence only; no task lease, verification or signing path',
                'deadline_seconds':LEASE_SECONDS,'escalation':'owner_review_required','signing':'ed25519-host-enrolled-role',
                'evidence':[],'supporting_evidence':[]})
            contract['evidence'].append(row)
            for r in [art.anchor(producer,mount_line)]:
                if r not in contract['supporting_evidence']:
                    contract['supporting_evidence'].append(r)
            contract.pop('fingerprint',None)
            contract['fingerprint']=fingerprint(contract)
    final_commit=head(root) if prepared is None else local_git(root,'rev-parse','HEAD').decode().strip()
    require(final_commit==commit,'Git changed during evidence collection')
    return {'schema':SCHEMA,'source_commit':commit,'approved_scope':sorted(scopes),
            'modules':modules,'domains':{k:{'members':sorted(v),'label':modules[min(v)]['domain_label'],
                         'basis':'tracked Python path package boundary'} for k,v in sorted(domain_members.items())},
            'contracts':contracts,'unknown':sorted(unknown,key=lambda x:canonical(x)),
            'scanned_python':len(python_docs),'tracked_candidates':len(inventory),
            **({'package_root_evidence':[{'root':r,'path':p,'blob':o} for r,p,o in roots]} if package_root is not None else {}),
            **layer}

@contextmanager
def dbstate(path,root,create=False,allow_legacy=False,readonly=False):
    p=Path(path).resolve()
    require(not p.is_relative_to(root) and p.parent.is_dir() and not Path(path).is_symlink(),'state must be outside project in an existing directory')
    if not p.exists():
        require(create and not readonly,'state does not exist: sync first')
        fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    db=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=5) if readonly else sqlite3.connect(p,timeout=5)
    try:
        db.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE')
        if not readonly: db.execute('CREATE TABLE IF NOT EXISTS org (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)')
        row=db.execute('SELECT payload FROM org WHERE id=1').fetchone()
        v=json.loads(row[0]) if row else {'schema':SCHEMA,'state_id':secrets.token_hex(16),'roles':{},'jobs':{},'history':[]}
        require(v['schema']==SCHEMA,'unsupported state')
        before='0'*64
        for index,row in enumerate(v['history'],1):
            body={k:x for k,x in row.items() if k!='sha256'}
            require(body['i']==index and body['prev']==before and row['sha256']==fingerprint(body),'broken organization event chain')
            before=row['sha256']
        for j in v['jobs'].values():
            if j['state'] in ('verified','needs_review'):
                if 'receipt_record' not in j:
                    require(allow_legacy,'missing local audit receipt');continue
                verify_attestation(v,j['receipt_record'])
                require(j['receipt']==fingerprint(j['receipt_record']) and all(j[k]==j['receipt_record'][k] for k in ('role','job','fingerprint')),'receipt audit drift')
        yield v
        if not readonly: db.execute('INSERT INTO org VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload',(canonical(v).decode(),))
        db.commit()
    except BaseException:
        db.rollback();raise
    finally:db.close()

def event(v,kind,**fields):
    h=v['history']; row={'i':len(h)+1,'kind':kind,'prev':h[-1]['sha256'] if h else '0'*64,**fields}
    h.append({**row,'sha256':fingerprint(row)})

def refresh(v,a):
    before=v.get('analysis')
    if before:
        require(before['approved_scope']==a['approved_scope'] and before.get('declaration_profile')==a.get('declaration_profile') and before.get('artifact_profile')==a.get('artifact_profile'),
                'approved scan scope and declaration profile immutable; use a new state')
    old=v['jobs']; new={}; retained=[]
    for p in a['contracts'].values():
        if p.get('relation_kind')=='generated_http_json' or p.get('intra_module'):
            # Do not claim an independent handoff between the same assigned owner.
            # The narrow prototype is evidence-only, not a role authorization.
            continue
        for side in ('consumer','provider'):
            module=a['modules'][p[side]]
            jid=short([p['contract_id'],side]); j=old.get(jid,{})
            same=j.get('fingerprint')==p['fingerprint']
            if same and j.get('state') in ('verified','needs_review','escalated'):
                new[jid]=j; retained.append(jid);continue
            permitted=sorted({e[side]['path'] for e in p['evidence']} |
                ({x['path'] for x in p.get('supporting_evidence',[]) }
                 if side=='consumer' and p.get('relation_kind') in {'source_dynamic_import','source_python_entrypoint'} else set()))
            rec={'job':jid,'contract':p['contract_id'],'role':module['role'],'side':side,'scope':permitted,
                 'fingerprint':p['fingerprint'],'evidence':p['evidence'],'weight':p['weight'],'state':'queued'}
            if same and j.get('state')=='leased':rec=j
            new[jid]=rec
    changed=[k for k in sorted(new) if k not in retained and new[k]!=old.get(k)]
    if before!=a:
        event(v,'sync',commit=a['source_commit'],retained=sorted(retained),needs_review=changed,removed=sorted(old.keys()-new.keys()))
    v['analysis']=a;v['jobs']=new
    return {'analysis':a,'retained':len(retained),'new_or_changed':changed}

def now():
    return int(time.time())

def expire(v,t):
    for j in v['jobs'].values():
        if j['state']=='leased' and t>=j['lease_until']:
            j['state']='escalated';j.pop('ticket')
            event(v,'expired',job=j['job'],escalation='owner_review_required')

def contract_state(v,cid):
    states={j['state'] for j in v['jobs'].values() if j['contract']==cid}
    if states=={'verified'}:return 'source_review_signed'
    if states & {'needs_review','escalated'}:return 'owner_review_required'
    return 'candidate'

def snapshot(v):
    analysis=v['analysis']
    return {'schema':SCHEMA,'source_commit':analysis['source_commit'],'approved_scope':analysis['approved_scope'],
            'domains':analysis['domains'],'modules':analysis['modules'],'unknown':analysis['unknown'],
            'contracts':{cid:{**p,'status':contract_state(v,cid)} for cid,p in analysis['contracts'].items()},
            'jobs':{k:{a:b for a,b in j.items() if a not in ('ticket','receipt_record')} for k,j in v['jobs'].items()},
            'event_count':len(v['history']),'scanned_python':analysis['scanned_python'],'tracked_candidates':analysis['tracked_candidates'],
            **{k:analysis[k] for k in ('declaration_profile','route_profile','scanned_manifests','artifact_profile','scanned_javascript','package_root_evidence') if k in analysis}}

def latest_change(v):
    """Read only the recorded delta of the newest distinct synchronized Git revision."""
    latest=None
    for item in reversed(v['history']):
        if item['kind']!='sync':continue
        if latest is None: latest=item
        elif item['commit']!=latest['commit']:
            require(latest['commit']==v['analysis']['source_commit'],'stale change batch; sync first')
            return latest
    return None  # initial admission is not a revision change

def claim(v,t,contract_ids=None,job_ids=None):
    expire(v,t);jobs=v['jobs']; active=[j for j in jobs.values() if j['state']=='leased']
    roles={j['role'] for j in active}; requests=[]; paths={p for j in active for p in j['scope']}
    for j in sorted(jobs.values(),key=lambda j:(-j['weight'],j['job'])):
        if len(active)+len(requests)>=CAPACITY:break
        if contract_ids is not None and j['contract'] not in contract_ids:continue
        if job_ids is not None and j['job'] not in job_ids:continue
        if j['state']!='queued' or j['role'] in roles or paths.intersection(j['scope']):continue
        roles.add(j['role']);paths.update(j['scope'])
        j.update(state='leased',ticket=secrets.token_hex(16),issued_commit=v['analysis']['source_commit'],lease_until=t+LEASE_SECONDS)
        a={k:j[k] for k in ('job','contract','role','side','scope','fingerprint','evidence','ticket','issued_commit','lease_until')}
        request={**a,'schema':SCHEMA,'action':'review_source_evidence','state_id':v['state_id'],
                 'constraints':{'write_paths':[],'network':False,'execute_target':False,'allowed_output':['verified','unverified'],'no_approval':True}}
        contract=v['analysis']['contracts'][j['contract']]
        if 'relation_kind' in contract:
            request.update(relation_kind=contract['relation_kind'],context={k:contract[k] for k in ('condition','subscriber','service_type','supporting_evidence') if k in contract})
        requests.append(request);event(v,'leased',job=j['job'],commit=j['issued_commit'],role=j['role'])
    return {'schema':SCHEMA,'bridge':'external_host_required','max_concurrent':CAPACITY,'requests':requests}

def pubkey(p):
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:k=load_pem_public_key(Path(p).read_bytes())
    except (TypeError,ValueError) as exc:raise ValueError('invalid role public key') from exc
    require(isinstance(k,Ed25519PublicKey),'requires Ed25519 role public key')
    return k.public_bytes_raw().hex()

def sign(key,request,decision,anchors):
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    try:k=load_pem_private_key(Path(key).read_bytes(),password=None)
    except (TypeError,ValueError) as exc:raise ValueError('invalid local private key') from exc
    require(isinstance(k,Ed25519PrivateKey),'requires Ed25519 role private key')
    b={a:request[a] for a in ('schema','state_id','job','ticket','role','issued_commit','fingerprint')};b.update(decision=decision,anchors=anchors)
    return {**b,'signature':k.sign(canonical(b)).hex()}

def verify_attestation(v,r):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    try:
        key=Ed25519PublicKey.from_public_bytes(bytes.fromhex(v['roles'][r['role']]))
        key.verify(bytes.fromhex(r['signature']),canonical({k:z for k,z in r.items() if k!='signature'}))
    except (InvalidSignature,ValueError,TypeError) as exc:raise ValueError('invalid receipt signature') from exc

def receive(v,r,t):
    expect={'schema','state_id','job','ticket','role','issued_commit','fingerprint','decision','anchors','signature'}
    require(set(r)==expect and r['schema']==SCHEMA and r['state_id']==v['state_id'],'invalid receipt schema or state')
    j=v['jobs'].get(r['job'])
    require(j and j['state']=='leased' and t<j['lease_until'] and all(j[k]==r[k] for k in ('ticket','role','issued_commit','fingerprint')), 'stale, expired or mismatched receipt')
    require(r['role'] in v['roles'] and r['decision'] in {'verified','unverified'},'unenrolled role or unknown decision')
    wanted={canonical(x[j['side']]) for x in j['evidence']}
    require(type(r['anchors'])is list,'receipt anchors must be a list')
    submitted=[canonical(a) for a in r['anchors']]
    require(set(submitted)<=wanted and len(submitted)==len(set(submitted)) and (r['decision']!='verified' or set(submitted)==wanted),'missing or out-of-scope evidence')
    verify_attestation(v,r)
    j.update(state='verified' if r['decision']=='verified' else 'needs_review',receipt=fingerprint(r),receipt_record=r)
    j.pop('ticket');event(v,'receipt',job=j['job'],role=j['role'],status=j['state'],digest=j['receipt'])
    return {'job':j['job'],'status':j['state'],'contract_status':contract_state(v,j['contract'])}


def reattach(v,r):
    """Add the original signed audit bytes, never change a verified decision."""
    require(type(r)is dict and r.get('state_id')==v['state_id'],'wrong legacy receipt state')
    j=v['jobs'].get(r.get('job',''))
    require(j and j['state'] in ('verified','needs_review') and 'receipt_record' not in j and j['receipt']==fingerprint(r)
            and all(j[k]==r.get(k) for k in ('role','job','fingerprint','issued_commit')),'not the original accepted audit receipt')
    require(any(x['kind']=='receipt' and x['job']==j['job'] and x['role']==j['role'] and x['digest']==j['receipt']
                for x in v['history']),'no matching historical receipt event')
    verify_attestation(v,r)
    j['receipt_record']=r
    event(v,'audit_attached',job=j['job'],digest=j['receipt'])
    return {'job':j['job'],'audit_attached':True,'status_unchanged':j['state']}

def getjson(path):
    p=Path(path);require(p.stat().st_size<=1_000_000,'input too large')
    def distinct(items):
        out=dict(items);require(len(out)==len(items),'duplicate JSON fields');return out
    return json.loads(p.read_bytes(),object_pairs_hook=distinct)

def get_observation(path):
    from .organization_declarations import decode
    if path=='-':
        data=sys.stdin.buffer.read(8193)
    else:
        p=Path(path);require(p.is_file(),'observation needs a normal file or stdin')
        with p.open('rb') as f:data=f.read(8193)
    require(len(data)<=8192,'observation input too large')
    return decode(data)


def module_archives(snapshot):
    """Generate scope-limited archives without raw attestations or tickets."""
    jobs=defaultdict(dict)
    for j in snapshot['jobs'].values():
        jobs[j['contract']][j['side']]={k:j[k] for k in ('state','issued_commit') if k in j}
    exchanges=defaultdict(list)
    for cid,c in snapshot['contracts'].items():
        for side in ('provider','consumer'):
            other='consumer' if side=='provider' else 'provider'
            exchanges[c[side]].append({
                'contract_id':cid,'side':side,'counterparty_module':c[other],
                'counterparty_role':snapshot['modules'][c[other]]['role'],
                'relation_kind':c.get('relation_kind','source_import'),
                'channel':'organize dispatch → host relay → signed receipt → organize receive',
                'evidence_version':c['fingerprint'],'status':c['status'],
                'side_states':jobs[cid],
            })
    unknown=defaultdict(list)
    for u in snapshot['unknown']:
        if 'path' in u: unknown[u['path']].append(u)
    return {mid:{'schema':1,'module_id':mid,'label':m['label'],'owner_role':m['role'],
                 'source_commit':snapshot['source_commit'],'event_count':snapshot['event_count'],
                 'paths':m['paths'],'handoffs':sorted(exchanges[mid],key=lambda x:x['contract_id']),
                 'unresolved':[u for f in m['paths'] for u in unknown[f]]}
            for mid,m in snapshot['modules'].items()}

def export(v,out,root,with_archives=False):
    from .knowledge_diagram import svg_diagram
    p=Path(out).resolve();require(not p.is_relative_to(root) and not p.exists() and p.parent.is_dir(),'export destination must be new and outside project')
    s=snapshot(v);nodes=[]
    for id,d in s['domains'].items():nodes.append({'module_id':id,'parent_id':None,'owner_role':'coordinator','paths':[],'status':'recorded'})
    for id,n in s['modules'].items():nodes.append({'module_id':id,'parent_id':n['domain'],'owner_role':n['role'],'paths':n['paths'],'status':'recorded'})
    pairs=[{'from':p['consumer'],'to':p['provider'],'status':'recorded' if p['status']=='source_review_signed' else 'candidate','contract_id':p['contract_id']} for p in s['contracts'].values()]
    graph={'project_id':'autonomous-organization','source_commit':s['source_commit'],'knowledge_gate':'passed' if pairs and all(x['status']=='recorded' for x in pairs) and not s['unknown'] else 'blocked',
           'nodes':nodes,'dependency_edges':pairs,'exchanges':[
             {'id':cid,'kind':'review','from_module':p['provider'],'to_modules':[p['consumer']],
              'target_commit':s['source_commit'],'status':'closed','replies':[
                {'module_id':p['consumer'],'target_commit':s['source_commit'],'decision':'accepted'}]}
             for cid,p in s['contracts'].items() if p['status']=='source_review_signed']}
    labels={'schema':1,'title':'源码证据 · 自动组织','modules':{**{k:n['label'] for k,n in s['modules'].items()},**{k:'领域 '+n['label'] for k,n in s['domains'].items()}}}
    if with_archives:
        labels['roles']={'coordinator':'总控',**{
            n['role']:PurePosixPath(n['label']).name[:9]+' · '+n['role'][-4:]
            for n in s['modules'].values()}}
    require(len(nodes)<=100,'artifact too wide; export a smaller scope')
    legacy_svg=svg_diagram(graph,labels)
    if 'declaration_profile' in s:
        from .organization_declarations import layers_svg
        svg=layers_svg(s)
    else:svg=legacy_svg
    with tempfile.TemporaryDirectory(prefix='.organization-',dir=p.parent) as scratch:
        staged=Path(scratch)/'snapshot';staged.mkdir(mode=0o700)
        (staged/'organization.json').write_bytes(canonical(s)+b'\n')
        (staged/'architecture.svg').write_bytes(svg)
        if with_archives:
            dest=staged/'modules';dest.mkdir()
            for mid,record in module_archives(s).items():
                (dest/(mid+'.json')).write_bytes(canonical(record)+b'\n')
        if svg is not legacy_svg:(staged/'organization-full.svg').write_bytes(legacy_svg)
        require(not p.exists(),'export destination appeared concurrently')
        staged.rename(p)
    return {'source_commit':s['source_commit'],'architecture_sha256':fingerprint(svg),'review_status':graph['knowledge_gate'],
            **({'module_archives':len(s['modules'])} if with_archives else {})}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='op',required=True)
    ans=sub.add_parser('sign')
    for k in ('request','private_key','decision','anchors'):ans.add_argument(k)
    for op in ('scan','sync','status','route','dispatch','enroll','receive','reattach','export'):
        a=sub.add_parser(op);a.add_argument('project')
        if op!='scan':a.add_argument('state')
        if op in ('scan','sync'):
            a.add_argument('--scope',action='append',required=True)
            a.add_argument('--declarations',choices=['manifest-v1'])
            a.add_argument('--artifacts',choices=['hosted-json-v1'])
        if op=='route':a.add_argument('observation')
        if op=='dispatch':
            selector=a.add_mutually_exclusive_group()
            selector.add_argument('--event')
            selector.add_argument('--changed-only',action='store_true')
        if op=='enroll':a.add_argument('role');a.add_argument('public_key');a.add_argument('--approved',action='store_true')
        if op in ('receive','reattach'):a.add_argument('receipt')
        if op=='export':
            a.add_argument('output')
            a.add_argument('--module-archives',action='store_true')
    a=p.parse_args(argv)
    try:
        op=a.op
        if op=='sign':
            value=sign(a.private_key,getjson(a.request),a.decision,getjson(a.anchors))
        else:
            root=Path(a.project).resolve(strict=True)
            if op=='scan':
                value=scan(root,a.scope,a.declarations,a.artifacts)
            elif op=='sync':
                candidate=scan(root,a.scope,a.declarations,a.artifacts)
                with dbstate(a.state,root,create=True) as v:value=refresh(v,candidate)
            else:
                actual=head(root)
                with dbstate(a.state,root,allow_legacy=(op=='reattach'),readonly=op in ('route','status','export')) as v:
                    require('analysis'in v and v['analysis']['source_commit']==actual,'state does not match Git; sync first')
                    if op=='status':value=snapshot(v)
                    elif op=='route' or op=='dispatch' and a.event:
                        from .organization_declarations import route
                        chosen=route(v['analysis'],get_observation(a.observation if op=='route' else a.event))
                        if op=='route':value=chosen
                        else:
                            value=(claim(v,now(),set(chosen['contract_ids'])) if chosen['status']=='candidate_matches'
                                   else {'schema':SCHEMA,'bridge':'external_host_required','max_concurrent':CAPACITY,'requests':[]})
                            value['routing']=chosen
                            value['unissued_contracts']=sorted(cid for cid in chosen['contract_ids'] if any(
                                j['contract']==cid and j['state']=='queued' for j in v['jobs'].values()))
                    elif op=='dispatch' and a.changed_only:
                        delta=latest_change(v)
                        job_ids=set(delta['needs_review']) if delta else set()
                        value=claim(v,now(),job_ids=job_ids)
                        value.update(change_commit=actual,removed_jobs=delta['removed'] if delta else [],
                                     remaining_jobs=sorted(j for j in job_ids if j in v['jobs'] and v['jobs'][j]['state']=='queued'))
                    elif op=='dispatch':value=claim(v,now())
                    elif op=='receive':value=receive(v,getjson(a.receipt),now())
                    elif op=='reattach':value=reattach(v,getjson(a.receipt))
                    elif op=='enroll':
                        require(a.approved and a.role in {m['role'] for m in v['analysis']['modules'].values()} and a.role not in v['roles'],'unknown, already recorded, or unapproved role')
                        k=pubkey(a.public_key);require(k not in v['roles'].values(),'distinct roles require distinct keys')
                        v['roles'][a.role]=k;event(v,'enrolled',role=a.role);value={'enrolled':a.role}
                    else:value=export(v,a.output,root,a.module_archives)
        print(json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2));return 0
    except (ValueError,KeyError,TypeError,OSError,sqlite3.Error,subprocess.SubprocessError) as exc:
        print('organize: '+str(exc),file=sys.stderr);return 2

if __name__=='__main__':
    raise SystemExit(main())
