"""Compile mandatory precedence before plan approval, never edit an active plan."""
from pathlib import Path
import json,sys,copy
def compile_plan(plan,pairs):
    plan=copy.deepcopy(plan);tasks=plan['tasks']
    for pair in pairs:
        a,b=pair.split('>')
        if a not in tasks or b not in tasks:raise ValueError('unknown task')
        if a not in tasks[b]['deps']:tasks[b]['deps'].append(a)
    seen=set()
    while len(seen)<len(tasks):
        more={k for k,t in tasks.items() if k not in seen and set(t['deps'])<=seen}
        if not more:raise ValueError('cycle or missing task')
        seen.update(more)
    plan['confirmed']=False
    return plan
if __name__=='__main__':
    src,dst,*pairs=sys.argv[1:]
    result=compile_plan(json.loads(Path(src).read_text('utf-8-sig')),pairs)
    with open(dst,'x',encoding='utf8') as f:json.dump(result,f,ensure_ascii=False,indent=2)

