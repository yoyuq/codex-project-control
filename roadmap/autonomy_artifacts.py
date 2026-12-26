"""Deterministic same-tree, atomic blind-run archive view (planned scopes, not comprehensive graph)."""
from pathlib import Path
from tempfile import TemporaryDirectory
from html import escape
from .implementation_handoff import gitstr
from .requirement_intake import encoded,sha
from .semantic_plan import need


def publish(out,s):
    if s['phase']!='accepted':
        return None
    commit,tree=s['candidate_commit'],s['candidate_tree']; repo=Path(s['base']['repo'])
    need(gitstr(repo,'rev-parse',commit+'^{tree}')==tree, 'archive commit-tree mismatch')
    plan=s['plan']; scope=[]; bindings=dict(commit=commit,tree=tree,plan_id=s['plan_id'])
    records={}
    for i,mod in enumerate(plan['modules']):
        tasks=[x for x in plan['tasks'] if x['module']==mod['id']]
        completed=[d for d in s['done'] if any(d['id']==t['id'] for t in tasks)]
        item=dict(**bindings,module=mod,tasks=tasks,receipts=completed,
                  owners=sorted({'implementer:'+str(d.get('worker_slot',0)) for d in completed}) or ['read_scope_only'])
        name=f'module-{i:02d}.json'; records[name]=encoded(item)+b'\n'; scope.append(name)
    graph=dict(**bindings,modules=plan['modules'],links=plan['links'],task_receipts=s['done'],
               module_archives=scope,reviewer='reviewer',acceptance=s['acceptance'],
               unknowns=plan['unknowns']+s['review']['unknowns'],coverage='reviewed_planned_scopes_only',
               whole_repository_verified=False)
    if s.get('provenance'): graph['provenance']=s['provenance']
    if s.get('reexamination'):
        from .autonomy_reexamine import public_summary
        graph['reexamination']=public_summary(s)
    from .requirement_intake import collect
    inventory, evidence = collect(repo,commit,s['base']['brief'])
    def belongs(path, scope):
        return path==scope or path.startswith(scope.rstrip('/')+'/')
    def assignment(row):
        return sorted(m['id'] for m in plan['modules'] if any(belongs(row['path'],x) for x in m['paths']))
    paths=[dict(path=v['path'],state=v.get('reason','static_ast_summary'),modules=assignment(v)) for v in evidence]
    unassigned=[r['path'] for r in paths if not r['modules']]
    scan=dict(**bindings,inventory=inventory,paths=paths,paths_not_assigned=unassigned,
              parsed_not_understood=True, runtime_graph_verified=False, original_checkout_mutated=False)
    records['repository-inventory.json']=encoded(scan)+b'\n'
    graph['inventory']={'file':'repository-inventory.json','unassigned_paths':len(unassigned),
                        'coverage':'tracked metadata; bounded production Python AST only'}
    records['architecture.json']=encoded(graph)+b'\n'
    coords={m['id']:(34+(i%3)*275,72+(i//3)*132) for i,m in enumerate(plan['modules'])}
    links=[]; nodes=[]
    for i,l in enumerate(plan['links']):
        x,y=coords[l['provider']]; xx,yy=coords[l['consumer']]
        if y==yy and x!=xx:
            a=x+210 if x<xx else x; b=xx if x<xx else xx+210
            n=29+i%4*8
            links.append(f'<path d="M{a} {y+n} H{b}"/>')
        else:
            # Route around boxes, not through their labels.
            a=x+105; b=xx+105; n=y+80+(i%4)*7
            links.append(f'<path d="M{a} {y+64} V{n} H{b} V{yy}"/>')
    for m in plan['modules']:
        x,y=coords[m['id']]; ids={t['id'] for t in plan['tasks'] if t['module']==m['id']}
        owner='/'.join(sorted({'worker '+str(d.get('worker_slot',0)) for d in s['done'] if d['id'] in ids})) or '仅分析'
        nodes.append(f'<rect x="{x}" y="{y}" width="210" height="64" rx="10" fill="#fff" stroke="#9eb1ca"/>'
                     f'<text x="{x+14}" y="{y+25}" font-size="16">{escape(m["id"][:24])}</text>'
                     f'<text x="{x+14}" y="{y+48}" font-size="12" fill="#516580">{escape(owner)}</text>')
    h=142+((len(coords)-1)//3)*132+26
    title=escape(f'CPC · {commit[:12]} / {tree[:12]}')
    records['architecture.svg']=(f'<svg xmlns="http://www.w3.org/2000/svg" width="820" height="{h}">'
      '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
      '<path d="M0 0L10 5L0 10Z" fill="#4569a0"/></marker></defs>'
      '<rect width="100%" height="100%" fill="#f4f7fb"/>'
      f'<g font-family="sans-serif" fill="#21334f"><text x="34" y="38" font-size="20">{title}</text>'
      '<g fill="none" stroke="#4569a0" stroke-width="1.8" marker-end="url(#arrow)">'
      +''.join(links)+'</g>'+''.join(nodes)+f'<text x="34" y="{h-14}" font-size="12" fill="#516580">→ 版本绑定 · JSON 文件交接</text></g></svg>').encode('utf-8')
    import hashlib
    refs={name:hashlib.sha256(body).hexdigest() for name,body in records.items()}
    records['manifest.json']=encoded(dict(**bindings,files=refs,snapshot_id=sha(refs)))+b'\n'
    target=out.root/('accepted-'+commit+'-v2-evidence')
    if not target.exists():
        with TemporaryDirectory(prefix='.archive-',dir=out.root) as scratch:
            temp=Path(scratch)/'snapshot'; temp.mkdir(mode=0o700)
            for name,body in records.items():
                (temp/name).write_bytes(body)
            try:
                temp.rename(target)
            except OSError:
                if not target.is_dir(): raise
    need({p.name for p in target.iterdir()}==set(records) and all(
         not (target/name).is_symlink() and (target/name).read_bytes()==body for name,body in records.items()),
         'accepted snapshot exists with different contents')
    return str(target)
