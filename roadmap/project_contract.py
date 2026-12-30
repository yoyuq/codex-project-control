"""Bind each parent clause to accountable tasks and final evidence."""
from . import obligations
from .contract import Blocked
from .task import need,sha,rawsha,read_json


def allocation(name,brief,parts):
    intent=obligations.parse(brief,project=True)
    if intent['target']=='workspace':
        raise Blocked('unsupported_delivery','Project integration currently exports patches only')
    members={name+'_'+p['id']:p for p in parts}
    rows=intent['clauses']
    known={r['id'] for r in rows}
    for part in parts:
        ids=part.get('covers',[])
        need(isinstance(ids,list) and set(ids)<=known,'foreign parent requirement ID')
    assignment={}
    for row in rows:
        owners=[n for n,part in members.items() if row['id'] in part.get('covers',[])]
        if row['kind'] in ('constraint','target','regression'):
            owners=list(members)
        elif len(members)==1 or (row['kind']=='behavior' and sum(r['kind']=='behavior' for r in rows)==1):
            owners=list(members)
        need(owners,'unallocated requirement: '+row['text'])
        if row['kind'] in ('documentation','example'):
            need(len(owners)==1,'one owner required for document or example')
        assignment[row['id']]=sorted(owners)
    for n in members:
        need(any(n in assignment[r['id']] for r in rows if r['kind']=='behavior'),
             'task has no parent behavior')
    return dict(intent=intent,owners=assignment)


def effective(project,lane):
    brief=lane['brief']
    for name,parent in project.get('requests',{}).items():
        if lane['id'] not in parent['jobs']:
            continue
        allocation_record=allocation(name,parent['brief'],parent['parts'])
        need(parent.get('allocation')==allocation_record,'parent contract missing or changed')
        rows=allocation_record['intent']['clauses']
        clauses=[r['text'] for r in rows if r['kind']!='behavior'
                 and lane['id'] in allocation_record['owners'][r['id']]]
        # Do not let a worker silently expand the parent document set.
        child=obligations.parse(brief)
        for p,line in child['documents'].items():
            parent=allocation_record['intent']
            need(parent['documents'].get(p)==line and parent.get('replace_lines',{}).get(p)==child.get('replace_lines',{}).get(p)
                 and any(r['kind']=='documentation' and r['paths']==[p] and r['text'] in clauses for r in rows),
                 'unapproved child document')
        present={r['text'] for r in child['clauses']}
        brief='\n'.join([brief]+[c for c in clauses if c not in present])
    intent=obligations.parse(brief)
    if intent['target']=='workspace':
        raise Blocked('unsupported_delivery','Requested workspace application cannot be reported as a patch')
    return brief,intent


def coverage(project,records):
    report={}
    for name,parent in project.get('requests',{}).items():
        allocation_record=allocation(name,parent['brief'],parent['parts'])
        need(allocation_record==parent.get('allocation') and parent['approval']['decision']=='accept',
             'parent review missing')
        rows=[]
        for item in allocation_record['intent']['clauses']:
            ids=allocation_record['owners'][item['id']]
            bindings={}
            for n in ids:
                r=records[n]
                need(parent['jobs'][n]==r['fact']['job_id'],'stale child in parent contract')
                matching=[c for c in r['coverage'] if c['kind']==item['kind'] and c['passed'] and
                          (item['kind']=='behavior' or c['text']==item['text'])]
                need(matching,'missing checked obligation: '+item['text'])
                bindings[n]=sha(matching)
            if item['kind']=='behavior':
                need(set(item['paths'])<={records[n]['plan']['path'] for n in ids},
                     'requested source missing from parent delivery')
            rows.append(dict(clause=item,owners=bindings))
        report[name]=rows
    return report


def validate_delivery(root,p):
    final=p.get('final')
    if not final:
        return
    folder=root/'integration'/final['composition_id']
    record=read_json(folder/'receipt.json')
    target=folder/'project.patch'
    need(sha(record)==final['seal'] and all(final.get(k)==v for k,v in record['receipt'].items())
         and not target.is_symlink() and str(target)==final['patch']
         and rawsha(target.read_bytes())==final['sha256']==record['patch'],'integrated delivery drift')
    need(record.get('requirements')==final.get('requirements') and 'requirements' in record,
         'missing integrated requirements')
