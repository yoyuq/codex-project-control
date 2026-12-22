"""Combine a verified feature receipt set and one native organizer export."""
import argparse
import hashlib
import html
import json
from pathlib import Path
import shutil
import tempfile
from .organize import require


def load(p):
    return json.loads(p.read_text(encoding='utf-8'))


def publish(native, verified, out):
    require(not out.exists() and out.parent.is_dir(), 'output must be a new directory')
    f=load(verified)
    s=load(native/'organization.json')
    commit=s['source_commit']; event=s['event_count']
    require(commit==f['final_commit'] and f['receipt_status'] in {'both_host_acknowledgements_match','both_local_workers_match'},
            'receipt and organizer source commits do not match')
    roles={s['modules'][mid]['role']:mid for mid in s['modules']}
    roles_pair=[r['role'] for r in f['stages']]
    a,b=(roles[r] for r in roles_pair)
    edge=[c for c in s['contracts'].values() if c['provider']==a and c['consumer']==b]
    require(len(edge)==1,'one current scanner-backed provider-to-consumer relation required')
    c=edge[0]
    contract=c['contract_id']
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    local=f['receipt_status']=='both_local_workers_match'
    channel=('Local subprocess DAG → checked Git stages → test receipts' if local else
             'Dot role relay → identified acknowledgements → CLI gate')
    banner='Local subprocess stages accepted' if local else 'Host-relayed paired acknowledgements accepted'
    ref={'plan_id':f['plan_id'],'source_commit':commit,'event_count':event,'source_contract_id':contract,
         'source_evidence_version':c['fingerprint'],'receipt_status':f['receipt_status'],'source_review_status':c['status'],
         'source_role':roles_pair[0], 'destination_role':roles_pair[1], 'channel':channel,
         'interface':f['handoff']['interface'], 'acceptance':f['handoff']['acceptance']}
    with tempfile.TemporaryDirectory(prefix='.feature-snapshot-',dir=out.parent) as staging:
        root=Path(staging)/'export'; shutil.copytree(native,root)
        for mid in s['modules']:
            p=root/'modules'/(mid+'.json'); m=load(p)
            require(m['source_commit']==commit and m['event_count']==event,'module archive is from another snapshot')
            if mid in (a,b):
                m['feature_handoff']=dict(ref,side='provider' if mid==a else 'consumer')
                p.write_text(json.dumps(m,ensure_ascii=False,sort_keys=True,indent=2)+'\n',encoding='utf-8')
        esc=html.escape
        svg=f'''<svg xmlns="http://www.w3.org/2000/svg" width="860" height="270" viewBox="0 0 860 270" data-source-commit="{commit}" data-event-count="{event}">
<rect width="860" height="270" fill="#f5f8fa"/>
<g font-family="sans-serif" fill="#15253a"><text x="37" y="49" font-size="27">Feature handoff · module roles</text>
<text x="37" y="75" font-size="13">{commit[:12]} · snapshot {event} · {contract}</text>
<rect x="37" y="105" width="287" height="100" rx="12" fill="#dcefe9"/><rect x="536" y="105" width="287" height="100" rx="12" fill="#ddeafb"/>
<text x="55" y="144" font-size="20">{esc(s['modules'][a]['label'])}</text>
<text x="55" y="172" font-size="13">{esc(roles_pair[0])}</text>
<text x="554" y="144" font-size="20">{esc(s['modules'][b]['label'])}</text>
<text x="554" y="172" font-size="13">{esc(roles_pair[1])}</text>
<path d="M 325 156 H 526 l -8 -7 m 8 7 l -8 7" fill="none" stroke="#244b7b" stroke-width="2"/>
<text x="353" y="141" font-size="13">Public API</text>
<text x="350" y="178" font-size="13">Structured result</text>
<text x="37" y="236" font-size="13">{banner} · Overall source review is independent.</text></g></svg>'''
        (root/'feature.svg').write_text(svg,encoding='utf-8')
        artifact_paths=['architecture.svg','organization.json','feature.svg']+[str(p.relative_to(root)) for p in sorted((root/'modules').glob('*.json'))]
        manifest=dict(ref, hashes={name:digest(root/name) for name in artifact_paths})
        (root/'feature-snapshot.json').write_text(json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2)+'\n',encoding='utf-8')
        require(not out.exists(),'output appeared concurrently')
        root.rename(out)
    return manifest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('native','verified','out'):
        p.add_argument(name,type=Path)
    a=p.parse_args()
    try:
        result=publish(a.native,a.verified,a.out)
        print(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True))
    except (ValueError, OSError, KeyError, TypeError) as e:
        p.exit(2,'feature-snapshot: '+str(e)+'\n')


if __name__=='__main__':
    main()
