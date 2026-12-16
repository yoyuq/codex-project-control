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
                check(f.is_file() and sha(f.read_bytes())==row.get('evidenceHash'),'报告文件或摘要不符')
                obj=json.loads(f.read_text('utf-8-sig'))
                for k in ('frozen','sessions','gates'):
                    check(obj[k]==row[k],k+' 与原始记录不符')
                check(obj['project']==project and obj['arm']==arm,'项目归属不符')
                check(obj.get('criticalDefects')==0 and type(obj['criticalDefects']) is int,'严重回归未排除')
                check(obj['changes'] and all(all(isinstance(x.get(k),str) and x[k].strip() for k in ('requirement','ticket','version','test')) for x in obj['changes']),'关键变更追溯不全')
                check(obj['tests'],'测试清单缺失')
                for filename,h in obj['tests'].items():
                    check(sha(local(folder,filename).read_bytes())==h,'测试证据缺失或变化')
                if project in ('web','game'):
                    check(row.get('review')==obj.get('review'),'人工来源不符')
                    for w in ('390','1440'):
                        f=local(folder,obj['screens'][w])
                        check(obj['screens'][w] in obj['tests'] and int.from_bytes(f.read_bytes()[16:20],'big')==int(w),'截图尺寸或证据错误')
                if project=='algorithm':check(metric(obj['speedup']) and obj['speedup']>=2 and obj['includesSetup'] is True and obj['trials']>=5,'算法基准不足')
                if project=='game':check(metric(obj['p95Frame']) and metric(obj['p95Input']) and obj['p95Frame']<=50 and obj['p95Input']<=150,'游戏帧时间或输入不达标')
                if arm=='rc':
                    check(all(not any(x.get('baseline',{}).values()) for x in row['sessions']),'正式验收计入全部新会话，禁止扣除起点')
                    check(obj['planSource']=='raw' and obj['controllerClosed'] is True,'总控未独立规划或计量未关闭')
                    check(obj['missionId'] and obj['decisionTrace'],'缺总纲或决策追溯')
                    expected={x['sid'] for x in row['sessions'] if x['category']=='管理'}
                    exams=obj['exams']
                    check(set(exams)==expected and len(expected)>=(2 if project=='web' else 1),'总控答卷不全')
                    for sid,exam in exams.items():
                        check(mission.digest(exam['key'])==exam['commitment'],'题库指纹不符')
                        scores=grade(exam['key'],exam['answers'])
                        check(all(g['passed'] is True for g in scores.values()),'认知实测缺项或未通过')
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
                    check(actual==x['model'] and end,'找不到匹配的原生用量')
                    baseline=x.get('baseline')
                    if baseline is not None:
                        check(arm=='rc' and x['category']=='管理' and set(baseline)=={'input_tokens','cached_input_tokens','output_tokens'},'不允许扣减该基线')
                        check(all(type(v)is int and v>=0 for v in baseline.values()),'计量起点无效')
                    for key,field in [('input_tokens','input'),('cached_input_tokens','cached'),('output_tokens','output')]:
                        check(x[field]==end[key]-(baseline[key] if baseline else 0),'原生增量不一致')
                except (KeyError,OSError,TypeError,ValueError,AttributeError) as e:
                    errors.append(f'{arm}/{project}/{i+1} 对账失败 {e}')
    return errors

def receipts(c):
    from meter import summarize
    s=c.read()
    check(not s.get('window') and s.get('hostWindows'),'总控未结算')
    totals=summarize(s['usage'])
    check(not totals['missing'] and not any((a.get('offline') and not a.get('deterministic')) or a.get('unknown') or a.get('state')=='执行中' for a in s['attempts'].values()),'存在模拟、缺口或在途调用')
    rows=[]
    for sid,part in totals['parts'].items():
        item=dict(sid=sid,matched=True,**part)
        found=[x for x in s['hostWindows'] if x['sid']==sid]
        if found:item.update(baseline=found[0]['base'],model=found[0]['model'])
        else:
            found=[x for x in list(s['attempts'].values())+s.get('controllers',[]) if x.get('sid')==sid]
            check(found,'未归属会话')
            item.update(model=found[0]['model'])
        rows.append(item)
    check(any(x['category']=='工程' for x in rows),'缺工程调用')
    errors=native_check({'rc':{'project':dict(sessions=rows)}})
    check(not errors,' '.join(errors))
    return rows

