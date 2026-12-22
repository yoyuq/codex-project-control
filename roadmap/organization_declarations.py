"""Read a bounded declarative profile without importing the surveyed application."""
import ast
from collections import defaultdict
from fnmatch import fnmatchcase
import json
from pathlib import PurePosixPath
import re

PROFILE = "manifest-v1"
NAME = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
SERVICE = re.compile(r"_[-A-Za-z0-9]{1,62}\._(?:tcp|udp)\.local\.\Z")
FIELDS = frozenset({"dependencies", "after_dependencies", "zeroconf"})
OTHER = frozenset({"homekit", "ssdp", "dhcp", "bluetooth", "mqtt", "usb"})
SPECIAL = frozenset({"_hap._tcp.local.", "_hap._udp.local."})
LIMIT = 262144


def distinct(items):
    value = dict(items)
    if len(value) != len(items):
        raise ValueError("duplicate JSON field")
    return value


def decode(raw):
    def invalid(value):
        raise ValueError("nonstandard JSON constant")
    return json.loads(raw, object_pairs_hook=distinct, parse_constant=invalid)


def key_lines(raw):
    """Offsets for outer fields. Never infer a key from quoted text in a value."""
    ws = re.compile(r"\s*")
    dec = json.JSONDecoder(object_pairs_hook=distinct)
    idx = ws.match(raw, ws.match(raw).end() + 1).end()
    result = {}
    while raw[idx] != "}":
        name, end = dec.raw_decode(raw, idx)
        result[name] = raw.count("\n", 0, idx) + 1
        start = ws.match(raw, ws.match(raw, end).end() + 1).end()
        _, after = dec.raw_decode(raw, start)
        idx = ws.match(raw, after).end()
        if raw[idx] != ",":
            break
        idx = ws.match(raw, idx + 1).end()
    return result


def manifest(path, blob, raw):
    value = decode(raw)
    if type(value) is not dict:
        raise ValueError("manifest must be a JSON object")
    parent = PurePosixPath(path).parent
    name = value.get("domain")
    if type(name) is not str or not NAME.fullmatch(name) or name != parent.name:
        raise ValueError("manifest domain does not match its directory")
    return dict(path=path, blob=blob, directory=str(parent), name=name,
                fields=value, lines=key_lines(raw.decode("utf-8")))


def anchor(record, line=1):
    return {"path": record["path"], "blob": record["blob"], "line": line}


def issues(record, field, reason, **fields):
    return {**anchor(record, record.get("lines", {}).get(field, 1)),
            "field": field, "reason": reason, **fields}


def spec(value, *, registered=False):
    if type(value) is str and not registered:
        value = {"type": value}
    if type(value) is not dict:
        raise ValueError("matcher is not declarative")
    identity = "domain" if registered else "type"
    if set(value) - {identity, "name", "properties"} or identity not in value:
        raise ValueError("unreviewed matcher fields")
    name = value.get("name")
    props = value.get("properties", {})
    def pattern(p):
        return type(p) is str and 0 < len(p) <= 300 and p.lower() == p
    if "name" in value and not pattern(name):
        raise ValueError("unreviewed name pattern")
    if type(props) is not dict or len(props) > 32 or not all(
        type(k) is str and 0 < len(k) <= 100 and pattern(v) for k, v in props.items()
    ):
        raise ValueError("unreviewed property matcher")
    if not registered and (type(value[identity]) is not str or not SERVICE.fullmatch(value[identity])):
        raise ValueError("invalid service identity")
    return value[identity], {"name":name, "properties":props}


def registry_rows(tree):
    """One top-level literal ZEROCONF registry, independent from its filename."""
    out = defaultdict(list)
    bindings = [n for n in tree.body if
                isinstance(n, ast.Assign) and any(isinstance(k, ast.Name) and k.id == "ZEROCONF" for k in n.targets)
                or isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == "ZEROCONF"]
    if len(bindings) != 1 or not isinstance(bindings[0].value, ast.Dict):
        return None
    for k, rows in zip(bindings[0].value.keys, bindings[0].value.values):
        if not isinstance(k, ast.Constant) or type(k.value) is not str or k.value in out or not isinstance(rows, (ast.List, ast.Tuple)):
            return None
        out[k.value] = []
        for row in rows.elts:
            if not isinstance(row, ast.Dict):
                return None
            keys = [x.value for x in row.keys if isinstance(x, ast.Constant) and type(x.value) is str]
            if len(keys) != len(row.keys) or len(set(keys)) != len(keys):
                return None
            try:
                value = ast.literal_eval(row)
            except (ValueError, SyntaxError, TypeError, RecursionError):
                return None
            domain = value.get("domain")
            if type(domain) is not str or not NAME.fullmatch(domain):
                return None
            try:
                _, matcher = spec(value, registered=True)
            except ValueError:
                matcher = None
            out[k.value].append((domain, matcher, row.lineno))
    return out


def dispatcher(tree):
    """Recognize a reviewed static source shape; a similar filename is not enough."""
    def dotted(call):
        f = call.func if isinstance(call, ast.Call) else call
        if isinstance(f, ast.Name):
            return f.id
        if isinstance(f, ast.Attribute):
            return dotted(f.value) + "." + f.attr
        return ""
    def has_call(value, name):
        return any(isinstance(c, ast.Call) and dotted(c) == name for c in ast.walk(value))
    def lookup(n):
        if isinstance(n, ast.Assign) and len(n.targets)==1:
            target, value = n.targets[0], n.value
        elif isinstance(n, ast.NamedExpr):
            target, value = n.target, n.value
        else:
            return False
        return (isinstance(target, ast.Name) and target.id=="matchers" and isinstance(value, ast.Call)
                and dotted(value)=="self.zeroconf_types.get" and len(value.args)==1
                and isinstance(value.args[0],ast.Name) and value.args[0].id=="service_type" and not value.keywords)
    def loop_shape(loop):
        if not (isinstance(loop,ast.For) and isinstance(loop.iter,ast.Name) and loop.iter.id=="matchers"
                and isinstance(loop.target,ast.Name) and loop.target.id=="matcher" and not loop.orelse):
            return False
        if any(isinstance(n,(ast.Break,ast.Return,ast.Raise,ast.While,ast.For,ast.Try))
               for body in loop.body for n in ast.walk(body)):
            return False
        if not has_call(loop,"discovery_flow.async_create_flow") or not has_call(loop,"_match_against_props"):
            return False
        if has_call(loop,"_memorized_fnmatch"):
            # Upstream ordered skip guards + unconditional final dispatch inside the loop.
            helper={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
            if not {"_match_against_props","_compile_fnmatch","_memorized_fnmatch"}<=helper.keys():
                return False
            h=helper["_match_against_props"]
            if not (has_call(h,"props.get") and has_call(h,"prop_val.lower") and has_call(h,"_memorized_fnmatch")
                    and has_call(helper["_compile_fnmatch"],"translate")
                    and has_call(helper["_memorized_fnmatch"],"_compile_fnmatch")
                    and isinstance(loop.body[-1],ast.Expr)
                    and isinstance(loop.body[-1].value,ast.Call)
                    and dotted(loop.body[-1].value)=="discovery_flow.async_create_flow"):
                return False
            skip=[n for n in ast.walk(loop) if isinstance(n,ast.Continue)]
            return len(skip)==2 and has_call(loop,"info.name.lower")
        # Equivalent only for the documented minimal single-if structural form.
        return len(loop.body)==1 and isinstance(loop.body[0],ast.If) and not loop.body[0].orelse and has_call(loop,"fnmatchcase")
    for cls in (x for x in tree.body if isinstance(x, ast.ClassDef)):
        for f in cls.body:
            if not isinstance(f, (ast.AsyncFunctionDef, ast.FunctionDef)) or f.name != "_async_process_service_update":
                continue
            nodes = list(ast.walk(f))
            lookups=[n for n in nodes if lookup(n)]
            loops=[n for n in nodes if loop_shape(n)]
            if len(lookups)==len(loops)==1 and lookups[0].lineno < loops[0].lineno:
                anchors=[lookups[0].lineno, loops[0].lineno]
                helper=next((n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="_match_against_props"),None)
                if helper:anchors.append(helper.lineno)
                return tuple(anchors)
    return None


def add_relations(records, docs, modules, fingerprint, short):
    """Return typed, scoped candidates and unknowns, never application commands."""
    pairs, unknown = {}, []
    by_name = defaultdict(list)
    for m in records.values():
        by_name[(str(PurePosixPath(m["directory"]).parent), m["name"])].append(m)
    registries = []
    routers = []
    for p, d in docs.items():
        if "tree" not in d:
            continue
        if PurePosixPath(p).name == "zeroconf.py":
            value = registry_rows(d["tree"])
            if value is not None:
                registries.append((d, value))
        match = dispatcher(d["tree"])
        if match:
            routers.append((d, match))
    route_sources = len(registries) == len(routers) == 1 and registries[0][0]["module"] != routers[0][0]["module"]
    scope_domains = {m["name"] for m in records.values()}
    ambiguity = len(scope_domains) != len(records)

    def create(kind, src, dst, evidence, data, weight):
        if src == dst:
            unknown.append({**evidence[0]["consumer"], "reason":"self_relation", "relation_kind":kind})
            return
        cid = short(["manifest-v1", kind, src, dst, data.get("service_type")])
        proto = {"contract_id":cid,"relation_kind":kind,"consumer":src,"provider":dst,
                 "sender_role":modules[dst]["role"],"receiver_role":modules[src]["role"],
                 "cross_domain":modules[src]["domain"] != modules[dst]["domain"],"weight":weight,
                 "weight_basis":{"admitted_declarative_scope":weight},
                 "input":"read-only committed declaration and exact line/blob anchors",
                 "output":"signed declaration evidence; never proof of setup or device activity",
                 "acceptance":"both assigned owners verify all their issued anchors; no execution or approval",
                 "deadline_seconds":1200,"escalation":"owner_review_required",
                 "signing":"ed25519-host-enrolled-role","evidence":evidence, **data}
        proto["fingerprint"] = fingerprint(proto)
        pairs[cid] = proto

    for m in records.values():
        src = docs[m["path"]]["module"]
        val = m["fields"]
        for key in sorted(OTHER & val.keys()):
            unknown.append(issues(m, key, "declaration_protocol_unimplemented"))
        for key, kind, w in (("dependencies","required_setup",6),("after_dependencies","optional_order",3)):
            names = val.get(key, [])
            if type(names) is not list or any(type(x) is not str or not NAME.fullmatch(x) for x in names):
                unknown.append(issues(m,key,"invalid_dependency_list"))
                continue
            if len(set(names)) != len(names):
                unknown.append(issues(m,key,"duplicate_dependency"))
                continue
            for n in sorted(names):
                target = by_name.get((str(PurePosixPath(m["directory"]).parent), n), [])
                if len(target) != 1:
                    unknown.append(issues(m,key,"target_not_in_admitted_scope",target=n))
                    continue
                dest=target[0]
                create(kind,src,docs[dest["path"]]["module"],[
                    {"consumer":anchor(m,m["lines"].get(key,1)),"provider":anchor(dest,dest["lines"].get("domain",1)),
                     "kind":kind,"symbol":n}],{"declared_target":n,
                     "condition":"always_required" if key=="dependencies" else "order_only_if_already_configured"},w)
        z = val.get("zeroconf", [])
        if type(z) is not list:
            unknown.append(issues(m,"zeroconf","invalid_zeroconf_list"))
            continue
        if not z:
            continue
        if not route_sources or ambiguity:
            unknown.append(issues(m,"zeroconf","registry_or_dispatch_unresolved"))
            continue
        registry, rows = registries[0]
        router, lines = routers[0]
        grouped = defaultdict(list)
        for raw in z:
            try:
                service, matcher = spec(raw)
            except ValueError:
                separate=raw if type(raw) is str else raw.get("type") if type(raw) is dict else None
                scoped={"service_type":separate} if type(separate) is str and SERVICE.fullmatch(separate) else {}
                unknown.append(issues(m,"zeroconf","matcher_shape_unreviewed",**scoped))
                continue
            if service in SPECIAL:
                unknown.append(issues(m,"zeroconf","special_homekit_semantics_unreviewed",service_type=service))
                continue
            grouped[service].append(matcher)
        for service, expected in sorted(grouped.items()):
            matched_rows = [(match,line) for domain,match,line in rows.get(service,[]) if domain==m["name"]]
            key = lambda val: json.dumps(val,sort_keys=True,ensure_ascii=True)
            if (len(expected)!=len(matched_rows) or sorted(map(key,expected))!=sorted(key(x[0]) for x in matched_rows)
                    or len(set(map(key,expected)))!=len(expected)):
                unknown.append(issues(m,"zeroconf","manifest_and_registry_not_exactly_reconciled",service_type=service))
                continue
            tag = anchor(m,m["lines"].get("zeroconf",1))
            evidence = [{"consumer":tag,"provider":anchor(router,line),"kind":"checked_dispatcher_source","symbol":service}
                        for line in lines]
            # Dispatcher role reviews scoped dispatcher and its generated registry,
            # which jointly define this boundary; neither grants execution permission.
            support = [anchor(registry,line) for _,line in matched_rows]
            evidence.extend({"consumer":tag,"provider":a,"kind":"reconciled_generated_registry","symbol":service} for a in support)
            create("conditional_fanout",src,router["module"],evidence,{"protocol":"zeroconf","service_type":service,
                "subscriber":m["name"],"matchers":expected,"supporting_evidence":support,
                "condition":"all_matching_in_scope_subscribers; no device or integration was run"},8+min(3,len(expected)))
    routing = {"profile":PROFILE,"condition_evidence":"checked_manifest_registry_and_dispatcher_shape",
               "registry_reconciled":bool(route_sources and not ambiguity),"scope_only":True,
               "external_subscribers_not_classified":{}}
    if route_sources and not ambiguity:
        registry, rows = registries[0]
        routing["registered_service_types"] = sorted(rows)
        # Counts only: never create a ticket or acknowledge an out-of-scope subscriber.
        routing["external_subscribers_not_classified"] = {service:len({d for d,_,_ in entries if d not in scope_domains})
                                                           for service,entries in sorted(rows.items())}
    return pairs, unknown, routing


def validate_event(data):
    if type(data) is not dict or set(data) != {"protocol","service_type","name","properties"}:
        raise ValueError("event must have protocol, service_type, name, properties")
    protocol,service,name,props=(data[x] for x in ("protocol","service_type","name","properties"))
    if type(protocol) is not str or not NAME.fullmatch(protocol) or type(service) is not str or not SERVICE.fullmatch(service):
        raise ValueError("invalid protocol or service type")
    if type(name) is not str or not 0<len(name)<=400 or type(props) is not dict or len(props)>64 or not all(
        type(k) is str and 0<len(k)<=100 and (v is None or type(v) is str and len(v)<=600) for k,v in props.items()
    ):
        raise ValueError("invalid observation name or property")
    return protocol,service,name,props


def route(analysis,data):
    protocol,service,name,props=validate_event(data)
    status = {"source_commit":analysis["source_commit"],"protocol":protocol,"service_type":service,
              "scope_only":True,"target_executed":False,"matches":[],"contract_ids":[]}
    profile=analysis.get("route_profile",{})
    if protocol!="zeroconf" or service in SPECIAL or not profile.get("registry_reconciled"):
        return {**status,"status":"unknown","reason":"protocol_or_source_evidence_unreviewed"}
    blocked=[x["reason"] for x in analysis["unknown"] if (x.get("field")=="zeroconf"
             and x.get("service_type",service)==service) or (PurePosixPath(x.get("path",".")).name=="manifest.json"
             and x["reason"] in {"manifest_rejected","protected_or_non_regular_source","blob_too_large"})]
    for cid,c in sorted(analysis["contracts"].items()):
        if c.get("relation_kind")!="conditional_fanout" or c["service_type"]!=service:
            continue
        def fits(m):
            return ((m["name"] is None or fnmatchcase(name.lower(), m["name"]))
                    and all(props.get(k) is not None and fnmatchcase(props[k].lower(),p) for k,p in m["properties"].items()))
        matched_rules=sum(fits(m) for m in c["matchers"])
        if matched_rules:
            status["matches"].append({"module":c["consumer"],"subscriber":c["subscriber"],"contract_id":cid,
                                      "matched_rule_count":matched_rules})
            status["contract_ids"].append(cid)
    status["matches"].sort(key=lambda x:x["subscriber"])
    outside=profile["external_subscribers_not_classified"].get(service,0)
    status["external_subscribers_not_classified"]=outside
    if blocked:
        return {**status,"status":"partial" if status["matches"] else "unknown","unknown_reasons":sorted(set(blocked))}
    if status["matches"]:
        return {**status,"status":"candidate_matches"}
    if outside:
        return {**status,"status":"unknown","reason":"unreviewed_out_of_scope_subscribers"}
    return {**status,"status":"no_admitted_match"}

def layers_svg(a):
    """Render actual organization edges; keep condition authority separate from code imports."""
    from html import escape
    from math import ceil
    short = a["source_commit"][:12]
    groups=[("source_import","源码导入"),("required_setup","必须先加载"),
            ("optional_order","已配置时排序"),("conditional_fanout","条件匹配分发")]
    modules=a["modules"]
    basename=lambda k:PurePosixPath(modules[k]["label"]).name
    sections=[(kind,label,[c for c in a["contracts"].values() if c.get("relation_kind")==kind])
              for kind,label in groups]
    width=1450
    height=142+sum(84+54*max(1,ceil(len(entries)/2)) for _,_,entries in sections)
    font="'Noto Sans CJK SC','Microsoft YaHei','sans-serif'"
    el=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">',
        '<title>项目组织关系：分层候选和签审</title><desc>管理标签与源码关系分开；不是运行拓扑。</desc>',
        '<defs><marker id="arr" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M1 1L7 4L1 7" fill="none" stroke="#72777f"/></marker></defs>',
        f'<rect width="{width}" height="{height}" fill="#fff"/>',
        f'<g font-family="{font}" fill="#1d2229">']
    def text(x,y,t,size=19,weight=500,anchor="start",color="#222730"):
        el.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}" fill="{color}">{escape(t)}</text>')
    def box(x,y,w,h,t,tip):
        el.append(f'<g><title>{escape(tip)}</title><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="#f6f7f8" stroke="#c8cbd0"/>')
        text(x+w//2,y+24,t,18,600,'middle')
        el.append('</g>')
    text(44,52,"项目组织关系",33,700)
    text(44,82,"Git "+short+"　 · 　"+str(len(modules))+" 个作用域模块　 · 　"+str(len(a["unknown"]))+" 个待核项",18,color="#565d67")
    text(1406,82,"候选 ≠ 已运行",18,500,'end',"#565d67")
    y=122
    used={}
    for _,_,entries in sections:
        for c in entries:
            used[basename(c["consumer"])]=used.get(basename(c["consumer"]),set()) | {c["consumer"]}
            used[basename(c["provider"])]=used.get(basename(c["provider"]),set()) | {c["provider"]}
    def label_of(mid):
        nm=basename(mid)
        if len(used[nm])>1:
            nm=modules[mid]["label"].rsplit('/',2)[-2]+'/'+nm
        return nm if len(nm)<=26 else nm[:23]+"…"
    for kind,label,entries in sections:
        el.append(f'<line x1="44" x2="1406" y1="{y}" y2="{y}" stroke="#dfe1e5"/>')
        text(44,y+36,label+"  ·  "+str(len(entries)),24,700)
        matches=sorted(entries,key=lambda c:(modules[c["consumer"]]["label"],modules[c["provider"]]["label"],c.get('service_type','')))
        for i,c in enumerate(matches):
            x=44+692*(i%2); z=y+54+54*(i//2)
            left,right=c["consumer"],c["provider"]
            if kind=="conditional_fanout": left,right=right,left
            box(x,z,204,37,label_of(left),modules[left]["role"])
            box(x+433,z,204,37,label_of(right),modules[right]["role"])
            dash=' stroke-dasharray="6 5"' if kind in ("optional_order","conditional_fanout") else ""
            el.append(f'<path d="M{x+207} {z+23}H{x+427}" stroke="#72777f" fill="none"{dash} marker-end="url(#arr)"/>')
            state="双方已签" if c["status"]=="source_review_signed" else "待核"
            t=c.get("service_type",state)
            if kind=="conditional_fanout" and c["status"]=="source_review_signed":t=t+" · 已签"
            text(x+318,z+17,t,13,500,'middle',"#626871")
        if not matches: text(44,y+78,"无范围内已辨认边",17,color="#666d77")
        y+=84+54*max(1,ceil(len(entries)/2))
    el.append("</g></svg>")
    return "".join(el).encode()
