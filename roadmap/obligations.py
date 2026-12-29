"""Map an entire request to evidence and permissions. Unknown clauses stop admission."""
import re
from .contract import Blocked, regression
from .organize import safe
from .task import need, rawsha, sha

PATH = r'(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.[A-Za-z][A-Za-z0-9]*'
FILE = re.compile(PATH)
DOC = re.compile(rf'(?:在|向|to\s+|in\s+)?\s*({PATH})\s*(?:中|里)?\s*'
                 r'(?:补充说明|注明|补充|写明|追加|写入|添加|说明|append|add|state|document)\s*[:：]?\s*(.+)',re.I)
EN_DOC = re.compile(rf'(?:add|append|document|state)\s+(.+?)\s+(?:in|to)\s+({PATH})',re.I)
ONLY = re.compile(r'(?:补丁)?(?:只(?:允许|能|可|准)?|仅(?:允许|能|可|限)?)(?:修改|编辑|改动|更改|改|涉及|写入)?'
                  r'|(?:only\s+(?:modify|edit|change|touch)|(?:modify|edit|change|touch)\s+only)\s+',re.I)
DENY = re.compile(r'(?:禁止|不得|不要|不能|不许|不允许|不准|别|勿|请勿|不能够|严禁|不|do not\s+|never\s+|no\s+|don.t\s+)',re.I)
ADDITION = r'(?:(?:新增|新建|创建|增加|添加)(?:任何|新|额外的?)?文件|(?:creat\w*|add\w*)\s+(?:any\s+)?(?:new\s+)?files?|new files?)'
TEST = re.compile(r'(?:(?:补充|新增|增加|添加|修改|改动|补上|编写|生成|新建|创建|更新|写|补|改|加)(?:对应的?|配套的?)?)?'
                  r'(?:回归|单元)?测试(?:文件|用例)?|(?:(?:add|write|update|modify|change|touch)\s+)?(?:regression |unit )?tests?',re.I)
TARGET = re.compile(r'(?:改到当前项目|应用到(?:当前)?工作区|写入工作区|apply to (?:the )?workspace)',re.I)
PATCH = re.compile(r'(?:不(?:要)?写入(?:工作区)?|仅生成补丁|只(?:给|要|生成)补丁|patch only|do not apply)',re.I)
ACTION = re.compile(r'(?:修复|修正|纠正|解决|调整|修改|更正|处理|修好|fix\b|repair\b|correct\b|resolve\b|adjust\b|update\b)',re.I)
EXTRA = re.compile(r'(?:新增|新建|创建|增加|补充|添加|输出|生成|优化|删除|重命名|发布|重构|实现|改写|修改|修复|禁止|只允许|不得|不要|不许|不能|文档|测试|只改|仅改|不能改|不改|不要动|只可|仅限|仅允许|严禁|禁止|限制|不允许|别动|只能|只准|不得|以及|'
                   r'\b(?:add|create|write|document|implement|refactor|update|fix|change|only|without|except|never|tests?)\b)',re.I)
READ_ONLY = re.compile(r'^\s*(?:请)?(?:不要修改|不要改动|别改|不修改|不要动|do not (?:modify|edit|change))[^，。；,;\n]*[。.]?\s*$|'
                       r'只(?:读|做设计|分析|解释|查看|检查|讨论|看)|仅(?:分析|查看|检查|讨论)|先不改|不(?:要)?改(?:动)?代码|'
                       r'不要修改代码|只提供方案|先别改|不动代码|read.only|no (?:changes|edits)|do not (?:edit|change|modify) (?:any )?code',re.I)


def split(text):
    """Keep each span in order. Never silently discard unclassified instructions."""
    for line in text.splitlines():
        if '==' in line and '(' in line:
            yield line.strip()
            continue
        for part in re.split(r'[,，。；;！!\n]|(?<!\.)\.(?=\s|$)|\b(?:and|also|then|but)\b|'
                             r'(?:同时|并且|然后|另外|并(?!发|行|集|且))',line,flags=re.I):
            if part.strip():
                yield part.strip()


def unresolved(text):
    raise Blocked('unmapped_requirement','No complete evidence or authorized operation for: '+text[:450])


def parse(text):
    result=dict(schema='cpc.obligations.v1',original=text,clauses=[],allow=None,deny=[],no_create=False,
                no_test=False,require_test=False,documents={},target=None)
    rows=result['clauses']
    for raw in split(text):
        part=re.sub(r'^(?:请帮我|帮我|请|please\s+|并|以及|还要)\s*','',raw.replace(chr(96),''),flags=re.I).strip()
        deny=DENY.match(part)
        only=ONLY.match(part)
        doc=DOC.fullmatch(part)
        en=EN_DOC.fullmatch(part)
        paths=FILE.findall(part)
        if PATCH.fullmatch(part) or TARGET.fullmatch(part):
            kind='target'
            mode='patch' if PATCH.fullmatch(part) else 'workspace'
            if result['target'] not in (None,mode):
                raise Blocked('scope_conflict','Conflicting delivery targets')
            result['target']=mode
        elif deny:
            kind='constraint'
            tail=part[deny.end():].strip()
            if re.fullmatch(ADDITION,tail,re.I):
                result['no_create']=True
            elif TEST.fullmatch(tail):
                result['no_test']=True
            elif paths and re.fullmatch(r'(?:修改|改动|编辑|触碰|改|动|写入|新建|新增|touch|edit|modify|change|create)?\s*'+PATH,tail,re.I):
                result['deny'].extend(paths)
            else:
                unresolved(part)
        elif only:
            kind='constraint'
            suffix=part[only.end():].strip()
            if not paths or not re.fullmatch(PATH+r'(?:\s*[、+]\s*'+PATH+r')*',suffix):
                unresolved(part)
            result['allow']=sorted(set(paths) if result['allow'] is None else set(paths)&set(result['allow']))
        elif TEST.fullmatch(part):
            result['require_test']=True
            kind='regression'
        elif doc or en:
            path,statement=doc.groups() if doc else tuple(reversed(en.groups()))
            if not safe(path) or not path.endswith(('.md','.txt')) or len(paths)!=1 or not statement.strip() or len(statement)>800:
                unresolved(part)
            if path in result['documents'] or re.search(r'并(?:且)?(?:修改|增加|新增|删除|重构)|禁止|不得|不要',statement):
                unresolved(part)
            result['documents'][path]=statement.strip(' "\'“”')
            need(result['documents'][path],'empty documentation requirement')
            kind='documentation'
        elif '==' in part and '(' in part:
            kind='example'
        else:
            action=ACTION.match(part)
            if not action or not part[action.end():].strip() or EXTRA.search(part[action.end():]) or len(paths)>1:
                unresolved(part)
            kind='behavior'
        if any(not safe(p) for p in paths):
            unresolved(part)
        rows.append(dict(id='requirement_'+str(len(rows)+1),text=raw,kind=kind,paths=paths))
    if sum(c['kind']=='behavior' for c in rows)!=1:
        unresolved(text)
    return result


def bind(intent,plan,original):
    source,test=plan['path'],plan['test']
    denied={p.casefold() for p in intent['deny']}
    def permitted(path):
        return (intent['allow'] is None or path in intent['allow']) and path.casefold() not in denied
    for row in intent['clauses']:
        if row['kind']=='behavior' and row['paths'] and row['paths']!=[source]:
            raise Blocked('scope_conflict','Selected source does not match '+row['text'])
    examples=[r for r in intent['clauses'] if r['kind']=='example']
    if examples:
        from .contract import literals
        import ast
        for row in examples:
            try:
                t=ast.parse(row['text'].removeprefix('assert '),mode='eval').body
                case=literals(t.left,t.comparators[0],plan['function']) if (
                    isinstance(t,ast.Compare) and len(t.ops)==1 and isinstance(t.ops[0],ast.Eq)) else None
            except (ValueError,TypeError,SyntaxError):
                case=None
            if not case or not any(sha(case)==sha({k:c[k] for k in case}) for c in plan['cases']):
                unresolved(row['text'])
    write_test=permitted(test) and not intent['no_test'] and not (intent['no_create'] and original[test] is None)
    if not write_test and intent['require_test']:
        raise Blocked('scope_conflict','Required regression artifact conflicts with the allowed paths or creation policy')
    docs=intent['documents']
    paths=[source]+([test] if write_test else [])+list(docs)
    for p in paths:
        if not permitted(p):
            raise Blocked('scope_conflict','Write forbidden for '+p)
        if original[p] is None and p!=test:
            raise Blocked('unsupported_scope','Only tracked documents can be updated: '+p)
    for p,line in docs.items():
        if line in original[p].decode('utf8'):
            raise Blocked('ambiguous_requirements','Statement already present in '+p)
    policy=dict(intent=intent,write_test=write_test,paths=sorted(paths),documents=docs,
                original={p:rawsha(v) if v is not None else None for p,v in original.items()})
    return policy


def additions(plan,original):
    scope=plan.get('scope',{})
    files={}
    if scope.get('write_test',True):
        test=plan['test']
        files[test]=regression(plan,(original[test] or b'').decode('utf8'))
    for p,text in scope.get('documents',{}).items():
        files[p]=original[p].decode('utf8')+'\n\n'+text+'\n'
    return files


def verify(plan,original,outputs,proof,patch):
    scope=plan['scope']
    need(scope==bind(parse(scope['intent']['original']),plan,original),'request policy drift')
    need(sorted(outputs)==scope['paths']==sorted(patch['changed_paths']),'incomplete or excessive Git changes')
    need(proof['tree']==patch['tree'] and proof['commit']==patch['commit'] and proof['passed'],
         'verification not bound to delivered candidate')
    checks=proof['checks']
    need(checks==[dict(id=k,passed=True) for k in check_ids(plan)],'missing required checks')
    for p,v in additions(plan,original).items():
        need(outputs[p]==v.encode(),'required artifact missing or altered')
    need(outputs[plan['path']]!=original[plan['path']],'missing production change')
    return [row | dict(passed=True,tree=patch['tree'],evidence=(
        row['paths'] if row['kind']=='documentation' else scope['paths'] if row['kind']=='constraint'
        else ['regression'] if row['kind']=='regression' else [c['id'] for c in checks]))
        for row in scope['intent']['clauses']]


def check_ids(plan):
    from .impact import checks
    return [c['id'] for c in plan['cases']]+['regression']+[
        'document_'+str(i) for i,_ in enumerate(sorted(plan.get('scope',{}).get('documents',{})))]+checks(plan)
