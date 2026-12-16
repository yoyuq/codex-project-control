"""Evidence checks are local preflight, not release authority."""
from core import local,sha,Path,check
from quality import grade
import json,mission
from strategy import metric
def verify(path,table):
    folder=Path(path).resolve().parent
    missing=[]
    for arm,projects in table.items():
        for project,row in projects.items():
            try:
                f=local(folder,row['evidence'])
                check(f.is_file() and sha(f.read_bytes())==row.get('evidenceHash'),'Report file or digest mismatch')
                obj=json.loads(f.read_text('utf-8-sig'))
                for k in ('frozen','sessions','gates'):
                    check(obj[k]==row[k],k+' Does not match original record')
                check(obj['project']==project and obj['arm']==arm,'Wrong project')
                check(obj.get('criticalDefects')==0 and type(obj['criticalDefects']) is int,'Critical regression not ruled out')
                check(obj['changes'] and all(all(isinstance(x.get(k),str) and x[k].strip() for k in ('requirement','ticket','version','test')) for x in obj['changes']),'Incomplete trace for key changes')
                check(obj['tests'],'Missing test list')
                for filename,h in obj['tests'].items():
                    check(sha(local(folder,filename).read_bytes())==h,'Test evidence missing or changed')
                if project in ('web','game'):
                    check(row.get('review')==obj.get('review'),'Human review origin mismatch')
                    for w in ('390','1440'):
                        f=local(folder,obj['screens'][w])
                        check(obj['screens'][w] in obj['tests'] and int.from_bytes(f.read_bytes()[16:20],'big')==int(w),'Invalid screenshot size or evidence')
                if project=='algorithm':check(metric(obj['speedup']) and obj['speedup']>=2 and obj['includesSetup'] is True and obj['trials']>=5,'Insufficient algorithm benchmarks')
                if project=='game':check(metric(obj['p95Frame']) and metric(obj['p95Input']) and obj['p95Frame']<=50 and obj['p95Input']<=150,'Game frame time or controls failed')
                if arm=='rc':
                    check(all(not any(x.get('baseline',{}).values()) for x in row['sessions']),'Include all new sessions in formal acceptance, Do not subtract opening usage')
                    check(obj['planSource']=='raw' and obj['controllerClosed'] is True,'Lead did not plan independently or accounting is open')
                    check(obj['missionId'] and obj['decisionTrace'],'Missing charter or decision history')
                    expected={x['sid'] for x in row['sessions'] if x['category']=='Management'}
                    exams=obj['exams']
                    check(set(exams)==expected and len(expected)>=(2 if project=='web' else 1),'Incomplete lead response')
                    for sid,exam in exams.items():
                        check(mission.digest(exam['key'])==exam['commitment'],'Question set fingerprint mismatch')
                        scores=grade(exam['key'],exam['answers'])
                        check(all(g['passed'] is True for g in scores.values()),'Missing or failed comprehension check')
            except (TypeError,KeyError,ValueError,OSError,AttributeError) as e:
                missing.append(arm+'/'+project+' / '+str(e))
    return missing


def native_check(table):
    import runner
    errors=[]
    for arm,projects in table.items():
        for project,row in projects.items():
            for i,x in enumerate(row['sessions']):
                try:
                    actual,mode,end=runner.native(x['sid'],None)
                    check(actual==x['model'] and end,'No matching native usage')
                    baseline=x.get('baseline')
                    if baseline is not None:
                        check(arm=='rc' and x['category']=='Management' and set(baseline)=={'input_tokens','cached_input_tokens','output_tokens'},'Baseline subtraction not allowed')
                        check(all(type(v)is int and v>=0 for v in baseline.values()),'Invalid start counter')
                    for key,field in [('input_tokens','input'),('cached_input_tokens','cached'),('output_tokens','output')]:
                        check(x[field]==end[key]-(baseline[key] if baseline else 0),'Native usage delta mismatch')
                except (KeyError,OSError,TypeError,ValueError,AttributeError) as e:
                    errors.append(f'{arm}/{project}/{i+1} Reconciliation failed {e}')
    return errors

def receipts(c):
    from meter import summarize
    s=c.read()
    check(not s.get('window') and s.get('hostWindows'),'Lead usage still open')
    totals=summarize(s['usage'])
    check(not totals['missing'] and not any((a.get('offline') and not a.get('deterministic')) or a.get('unknown') or a.get('state')=='Running' for a in s['attempts'].values()),'Simulated data, gaps or pending calls')
    rows=[]
    for sid,part in totals['parts'].items():
        item=dict(sid=sid,matched=True,**part)
        found=[x for x in s['hostWindows'] if x['sid']==sid]
        if found:item.update(baseline=found[0]['base'],model=found[0]['model'])
        else:
            found=[x for x in list(s['attempts'].values())+s.get('controllers',[]) if x.get('sid')==sid]
            check(found,'Unassigned session')
            item.update(model=found[0]['model'])
        rows.append(item)
    check(any(x['category']=='Engineering' for x in rows),'Missing engineering calls')
    errors=native_check({'rc':{'project':dict(sessions=rows)}})
    check(not errors,' '.join(errors))
    return rows

