"""Narrow opt-in profile for static, hosted JSON artifact references."""
import ast
from collections import defaultdict
from pathlib import PurePosixPath
import re

PROFILE = 'hosted-json-v1'
SEGMENT = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*\Z')


def dotted(n):
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        return (dotted(n.value) or '') + '.' + n.attr
    return None


def string(n):
    return n.value if isinstance(n, ast.Constant) and type(n.value) is str else None


def evaluate(expr, env, param):
    if isinstance(expr, ast.Name):
        return env.get(expr.id)
    d = dotted(expr)
    if d == param + '.site_dir':
        return ('output', ())
    if not isinstance(expr, ast.Call) or expr.keywords:
        return None
    f = dotted(expr.func)
    args = expr.args
    if f == 'os.path.dirname' and len(args) == 1 and isinstance(args[0], ast.Call):
        a = args[0]
        if dotted(a.func) == 'os.path.abspath' and not a.keywords and len(a.args) == 1 and dotted(a.args[0]) == '__file__':
            return ('local', ())
    if f == 'os.path.join' and len(args) > 1:
        base = evaluate(args[0], env, param)
        parts = [string(x) for x in args[1:]]
        if base and all(p and SEGMENT.fullmatch(p) and p not in ('.', '..') for p in parts):
            return (base[0], base[1] + tuple(parts))
    return None


def assignments(body, env, param):
    for node in body:
        yield node
        # Invalidate a name after a non-unique or conditional write.
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            old = name in env
            value = evaluate(node.value, env, param)
            env[name] = None if old else value
        elif not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            for n in ast.walk(node):
                if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                    env[n.id] = None


def py_evidence(doc):
    tree = doc['tree']
    globals_ = {}
    list(assignments(tree.body, globals_, ''))
    produced = []
    uncertain_writers = []
    mounts = []
    # Restrict to top-level functions and first-level methods, same file only.
    functions = [x for x in tree.body if isinstance(x, ast.FunctionDef)]
    for cls in (x for x in tree.body if isinstance(x, ast.ClassDef)):
        functions.extend(x for x in cls.body if isinstance(x, ast.FunctionDef))
    for f in functions:
        positional = f.args.posonlyargs + f.args.args
        args = [x.arg for x in positional if x.arg not in {'self', 'cls'}]
        if len(args) != 1:
            continue
        param = args[0]
        env = dict(globals_)
        # Mount registration can be guarded. This proves a conditional source
        # declaration, not that any particular build enabled the mount.
        def mounts_in(body, state):
            for st in assignments(body, state, param):
                if isinstance(st, ast.If):
                    mounts_in(st.body, dict(state))
                    mounts_in(st.orelse, dict(state))
                if not isinstance(st, ast.Expr) or not isinstance(st.value, ast.Call):
                    continue
                call = st.value
                if dotted(call.func) == param+'.theme.dirs.append' and len(call.args) == 1 and not call.keywords:
                    sub = evaluate(call.args[0], state, param)
                    if sub and sub[0] == 'local' and sub[1]:
                        mounts.append((str(PurePosixPath(doc['path']).parent.joinpath(*sub[1])), st.lineno))
        mounts_in(f.body, dict(env))
        direct={id(st.value) for st in f.body if isinstance(st, ast.Expr)}
        uncertain_writers.extend(x.lineno for x in ast.walk(f)
            if isinstance(x, ast.Call) and dotted(x.func)=='utils.write_file' and id(x) not in direct)
        for st in assignments(f.body, env, param):
            if not isinstance(st, ast.Expr) or not isinstance(st.value, ast.Call):
                continue
            call = st.value
            if dotted(call.func) != 'utils.write_file' or len(call.args) != 2 or call.keywords:
                continue
            out = evaluate(call.args[1], env, param)
            if out and out[0] == 'output' and len(out[1]) > 1 and out[1][-1].endswith('.json'):
                produced.append(('/'.join(out[1]), st.lineno))
            else:
                uncertain_writers.append(st.lineno)
    return produced, mounts, uncertain_writers


# A restricted JavaScript lexer. Entire quoted strings, comments and templates
# remain opaque; only token shapes below count. No JavaScript is evaluated.
TOKEN = re.compile(r'''(?P<space>\s+)|(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)|(?P<string>"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*')|(?P<template>`(?:\\.|[^`\\])*`)|(?P<ident>[A-Za-z_$][A-Za-z0-9_$]*)|(?P<punct>===|!==|==|!=|=>|\+\+|--|\+=|-=|.)''')
JS_ID = re.compile(r'[A-Za-z_$][A-Za-z0-9_$]*\Z')


def js_tokens(raw):
    tokens = []
    line = 1
    for m in TOKEN.finditer(raw):
        value = m.group()
        kind = m.lastgroup
        if (kind == 'punct' and value in {'"', "'", '`', '/', '\\'}) or kind == 'template':
            raise ValueError('unclosed JS literal')
        if kind not in {'space', 'comment'}:
            tokens.append((kind, value, line))
        line += value.count('\n')
    return tokens


def js_string(tok):
    if tok[0] == 'string' and '\\' not in tok[1]:
        return tok[1][1:-1]
    return None


def js_evidence(raw):
    t = js_tokens(raw)
    v = [x[1] for x in t]
    n = len(t)
    # Track lexical block chains. Qualify only unshadowed, same-function
    # declarations; reject constructs outside this recognizer.
    frames=[]
    stack=[]
    for k,val in enumerate(v):
        frames.append(tuple(stack))
        if val=='{' and t[k][0]=='punct':
            stack.append(k)
        elif val=='}' and t[k][0]=='punct':
            if not stack:
                raise ValueError('unbalanced JS block')
            stack.pop()
    if stack or '=>' in v or 'with' in v or 'eval' in v:
        raise ValueError('unsupported JS binding context')
    def unsafe_binding(name):
        for k,value in enumerate(v):
            if value!='function' or k+2>=n:
                continue
            j=k+1
            if JS_ID.fullmatch(v[j]):
                if v[j]==name:
                    return True
                j+=1
            if v[j]=='(':
                try: close=v.index(')',j+1)
                except ValueError: return True
                if name in v[j+1:close]:
                    return True
        return any(v[k]==name and v[k-1] in {'var','let','const','class'} and v[k+1]!='='
                   for k in range(1,n-1))
    # Only XMLHttpRequest opened as a GET is admitted. All unknown expressions,
    # unqualified basename strings and ambiguous assignments fail closed.
    for i in range(0, n - 9):
        if (v[i+1:i+4] != ['.', 'open', '('] or not JS_ID.fullmatch(v[i]) or
                (i>0 and v[i-1] not in {'{','}',';'})):
            continue
        if js_string(t[i+4]) != 'GET' or v[i+5] != ',' or not JS_ID.fullmatch(v[i+6]) or v[i+7] not in {')', ','}:
            continue
        req, url = v[i], v[i+6]
        bind = [j for j in range(n-1) if v[j] == req and v[j+1] in {'=', '+=', '-=', '++', '--'}]
        if (len(bind) != 1 or bind[0] >= i or unsafe_binding(req) or unsafe_binding('XMLHttpRequest') or
                any(v[k:k+2] in (['XMLHttpRequest','='],['XMLHttpRequest', '+=']) for k in range(n-1)) or
                frames[bind[0]] != frames[i] or bind[0]==0 or v[bind[0]-1] not in {'var','let','const'} or
                v[bind[0]+1:bind[0]+7] != ['=', 'new', 'XMLHttpRequest','(',')',';']):
            continue
        b = [j for j in range(n-1) if v[j] == url and v[j+1] in {'=', '+=', '-=', '++', '--'}]
        if (len(b) not in {1, 2} or unsafe_binding(url) or any(j >= i or v[j+1] != '=' for j in b) or
                frames[b[0]]!=frames[i] or b[0]==0 or v[b[0]-1] not in {'var','let','const'}):
            yield None, t[i][2], 'artifact_url_binding_unresolved'
            continue
        j = b[0]
        absolute = js_string(t[j+2])
        relative_alt = None
        if not absolute and j+5<n and v[j+3] == '+' and v[j+5] == ';':
            suffix = js_string(t[j+4])
            base = v[j+2]
            bases = [k for k in range(n-1) if v[k] == base and v[k+1] in {'=', '+=', '-=', '++', '--'}]
            if len(bases)==1 and not unsafe_binding(base) and frames[bases[0]] == () and bases[0] > 0 and v[bases[0]-1] in {'var','let','const'}:
                k=bases[0]
                seq=v[k+2:k+10]
                # Restricted mutability/branch shape; guard role remains source-only.
                if len(seq)==8 and js_string(t[k+2])=='function' and seq[1:5]==['===','typeof','importScripts','?'] and js_string(t[k+7])=='.' and seq[6]==':':
                    root=js_string(t[k+9])
                    if root and root.startswith('/') and suffix and suffix.startswith('/'):
                        absolute=root.rstrip('/')+suffix
        elif v[j+3] != ';':
            absolute=None
        if len(b)==2:
            k=b[1]
            relative_alt=js_string(t[k+2]) if k+3<n and v[k+3]==';' else None
            guard=v[k-8:k]
            if (not relative_alt or len(guard)!=8 or guard[:2]!=['if','('] or
                    js_string(t[k-6])!='function' or guard[3:]!=['===','typeof','importScripts',')','{'] or
                    frames[k]!=frames[i]+(k-1,) or k+4>=n or v[k+4]!='}' or i<=k+4):
                absolute=None
        parts=absolute[1:].split('/') if absolute and absolute.startswith('/') else []
        if len(parts)<2 or not all(SEGMENT.fullmatch(p) and p not in {'.','..'} for p in parts) or not parts[-1].endswith('.json'):
            yield None, t[i][2], 'artifact_url_binding_unresolved'
            continue
        if relative_alt and relative_alt!=parts[-1]:
            yield None, t[i][2], 'artifact_relative_branch_unresolved'
            continue
        yield '/'.join(parts), t[i][2], None


def anchor(doc,line):
    return {'path':doc['path'],'blob':doc['blob'],'line':line}


def links(python_docs, scripts):
    producers=defaultdict(list)
    for d in python_docs:
        observed,mounts,uncertain=py_evidence(d)
        for line in sorted(set(uncertain)):
            yield None,{**anchor(d,line),'reason':'artifact_writer_binding_unresolved'}
        for path,line in observed:
            producers[path].append((d,line,mounts,uncertain))
    for s in scripts:
        try:
            for path,line,reason in js_evidence(s['raw']):
                if reason:
                    yield None, {**anchor(s,line),'reason':reason}
                    continue
                matches=producers[path]
                if len(matches)!=1:
                    yield None, {**anchor(s,line),'reason':'artifact_producer_missing_or_ambiguous','artifact':path}
                    continue
                p,pl,mounts,uncertain=matches[0]
                if uncertain:
                    yield None, {**anchor(s,line),'reason':'artifact_producer_writes_ambiguous','artifact':path}
                    continue
                expected=PurePosixPath(path).parent
                compatible=[]
                for mount,ml in mounts:
                    jp=PurePosixPath(s['path'])
                    if jp.is_relative_to(mount) and jp.relative_to(mount).parent==expected:
                        compatible.append(ml)
                if len(compatible)!=1:
                    yield None, {**anchor(s,line),'reason':'artifact_published_scope_unresolved','artifact':path}
                    continue
                yield (p,s,path,pl,line,compatible[0]),None
        except (UnicodeError,ValueError):
            yield None,{**anchor(s,1),'reason':'artifact_script_lexically_unresolved'}
