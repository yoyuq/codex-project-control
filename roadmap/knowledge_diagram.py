"""Presentation-only projection of a verified knowledge graph into local SVG."""
from __future__ import annotations

from collections import defaultdict
from html import escape
from pathlib import Path
import math
import shutil
import subprocess
import tempfile
import unicodedata


def checked_labels(value, graph):
    """Display overrides do not assign ownership or alter source evidence."""
    if value is None:
        return {}
    if (type(value) is not dict or not set(value) <= {"schema", "title", "modules", "roles"}
            or type(value.get("schema")) is not int or value.get("schema") != 1):
        raise ValueError("diagram labels: expected schema 1 with optional title, modules and roles")
    def valid(s):
        return (isinstance(s, str) and 0 < len(s.strip()) <= 80 and len(s) <= 80
                and not any(unicodedata.category(c)[0] == "C" for c in s))
    if "title" in value and not valid(value["title"]):
        raise ValueError("diagram labels: title must be 1–80 printable characters")
    allowed = {
        "modules": {n["module_id"] for n in graph["nodes"]},
        "roles": {n.get("owner_role") for n in graph["nodes"]} - {None, ""},
    }
    for key, known in allowed.items():
        aliases = value.get(key, {})
        if (type(aliases) is not dict or not set(aliases) <= known
                or not all(valid(s) for s in aliases.values())):
            raise ValueError(f"diagram labels: {key} must map known identifiers to short printable labels")
        if aliases and len({aliases.get(k, k).casefold().strip() for k in known}) != len(known):
            raise ValueError(f"diagram labels: {key} use ambiguous duplicate names")
    return value


def runtime_pairs(data, graph, repo, under):
    """Accept a selected R3 observation report, never synthesize execution from static edges."""
    if (type(data) is not dict or type(data.get("schema")) is not int or data.get("schema") != 1
            or data.get("mode") != "runtime_observation" or data.get("source_commit") != graph["source_commit"]
            or type(data.get("exit_code")) is not int or data.get("exit_code") != 0
            or data.get("truncated") is not False
            or type(data.get("runtime_observed")) is not list):
        raise ValueError("diagram runtime: expected a successful, untruncated R3 observation at the exact Git revision")
    def find(path):
        return next((n["module_id"] for n in graph["nodes"] if any(under(path, p) for p in n["paths"])), None)
    pairs = set()
    for row in data["runtime_observed"]:
        if (type(row) is not dict or row.get("phase") not in {"module_body", "python_frame"}
                or type(row.get("profile_events")) is not int or row["profile_events"] <= 0):
            raise ValueError("diagram runtime: invalid observation row")
        src = find(repo.evidence(row.get("caller_evidence"), graph["source_commit"]))
        dst = find(repo.evidence(row.get("callee_evidence"), graph["source_commit"]))
        if row["phase"] == "python_frame" and src and dst and src != dst:
            pairs.add((src, dst))
    return pairs


def compact(s, limit):
    """Bound label display width, while tooltips retain the whole string."""
    w = 0
    for i, c in enumerate(s):
        w += 2 if unicodedata.east_asian_width(c) in {"F", "W"} else 1
        if w > limit:
            return s[:i - 1] + "…"
    return s


def text(x, y, value, cls="note", limit=42):
    return (f'<text x="{x:g}" y="{y:g}" class="{cls}">'
            f'{escape(compact(value, limit))}<title>{escape(value)}</title></text>')


def corners(points):
    x, y = points[0]
    result = f"M{x:g} {y:g}"
    for (ax, ay), (x, y), (bx, by) in zip(points, points[1:], points[2:]):
        i, j = math.hypot(ax-x, ay-y), math.hypot(bx-x, by-y)
        if not i or not j:
            continue
        r = min(9, i/2, j/2)
        result += (f"L{x+(ax-x)*r/i:g} {y+(ay-y)*r/i:g}"
                   f"Q{x:g} {y:g} {x+(bx-x)*r/j:g} {y+(by-y)*r/j:g}")
    x, y = points[-1]
    return result + f"L{x:g} {y:g}"


def line(points, kind, src, dst, label="", **details):
    attrs = {"kind": kind, "from": src, "to": dst, **details}
    data = " ".join(f'data-{key}="{escape(str(value), quote=True)}"' for key, value in attrs.items())
    return (f'<path class="edge {kind}" {data} d="{corners(points)}" marker-end="url(#arrow)">'
            f'<title>{escape(label or f"{src} → {dst}")}</title></path>')


def svg_diagram(graph, labels=None, observed=()):
    """Round gray cards and orthogonal linework, with deterministic cycle handling."""
    labels = checked_labels(labels, graph)
    nodes = {n["module_id"]: n for n in graph["nodes"]}
    def label(mod):
        return labels.get("modules", {}).get(mod, mod)
    def owner(mod):
        role = nodes[mod].get("owner_role")
        return labels.get("roles", {}).get(role, role) if role else None
    static = defaultdict(set)
    for e in graph["dependency_edges"]:
        static[e["from"], e["to"], e["status"]].add(e.get("contract_id", "候选"))
    for src, dst in observed:
        static[src, dst, "observed"].add("本次探针")
    current = [e for e in graph["exchanges"] if e["target_commit"] == graph["source_commit"]
               and e["status"] != "historical"]
    involved = {m for a, b, _ in static for m in (a, b)}
    involved.update(m for e in current for m in [e["from_module"], *e["to_modules"]])
    modules = {m for m, n in nodes.items() if n["parent_id"] is not None or n["paths"] or m in involved}
    if not modules:
        modules = set(nodes)
    order = []
    # Prefer links left→right for confirmed source dependencies, not for execution callbacks.
    remaining = set(modules)
    while remaining:
        counts = {m: sum(b == m and a in remaining for a, b, k in static if k == "recorded" and a != b)
                  for m in remaining}
        chosen = min(remaining, key=lambda m: (counts[m], m))
        order.append(chosen)
        remaining.remove(chosen)
    n = len(order)
    gap = 78
    box = 230
    w = max(960, 112 + n * box + (n - 1) * gap)
    x0 = (w - n * box - (n - 1) * gap) / 2
    index = {m: i for i, m in enumerate(order)}
    x = {m: x0 + i * (box + gap) for m, i in index.items()}
    adjacency, routes = defaultdict(list), []
    for key in sorted(static, key=lambda k: (k[2] != "recorded", *k)):
        src, dst, kind = key
        if src == dst:
            continue
        ia, ib = index[src], index[dst]
        if abs(ia - ib) == 1:
            adjacency[min(ia, ib)].append(key)
        else:
            routes.append(key)
    tracks = {"top": [], "bottom": []}
    def interval(edge):
        return tuple(sorted((index[edge[0]], index[edge[1]])))
    def span(edge):
        a, b = interval(edge)
        return b-a
    def crosses(edge, other):
        a,b=interval(edge); c,d=interval(other)
        return a<c<b<d or c<a<d<b
    # Place long lines outermost and separate crossing intervals when possible.
    for key in sorted(routes, key=lambda k: (-span(k), k[2] != "recorded", k)):
        side=min(tracks,key=lambda t:(sum(crosses(key, o) for o in tracks[t]),len(tracks[t]),t!="top"))
        tracks[side].append(key)
    for series in tracks.values():
        series.sort(key=lambda k:(span(k), k[2] == "recorded", k))
    comm = [(e,m,next((r for r in e["replies"] if r["module_id"]==m
                      and r["target_commit"]==graph["source_commit"]),None))
            for e in current for m in e["to_modules"]]
    top = 80 + (86 * len(comm) + 34 if comm else 76)
    oy = top + 35 + 24 * len(tracks["top"])
    bottom = oy+112
    ley = bottom + 96 + 24 * len(tracks["bottom"])
    height = ley+56
    esc = escape
    source = esc(graph["source_commit"], quote=True)
    status = esc(graph["knowledge_gate"], quote=True)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{height}" viewBox="0 0 {w} {height}" data-source-commit="{source}" data-knowledge-gate="{status}">',
             '<title>'+esc(labels.get("title", graph["project_id"]+" 模块关系"))+'</title>',
             '<defs><marker id="arrow" viewBox="0 0 14 14" refX="11" refY="7" markerWidth="14" markerHeight="14" markerUnits="userSpaceOnUse" orient="auto"><path d="M5 1.8L11 7 5 12.2" fill="none" stroke="#697076" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></marker></defs>',
             '<style>text{font-family:"Noto Sans CJK SC","Microsoft YaHei",sans-serif;text-anchor:middle;fill:#282a2c}.header{font-weight:700;font-size:28px}.name{font-weight:700;font-size:22px}.person{font-weight:700;font-size:19px}.note{font-size:15px;fill:#42474c}.tiny{font-size:12px;fill:#51565b}.card{fill:#f2f2f2;stroke:#d5d6d7;stroke-width:1.4}.edge{fill:none;stroke:#697076;stroke-width:1.65;stroke-linecap:round;stroke-linejoin:round}.candidate{stroke-dasharray:2 4}.observed{stroke-dasharray:6 5}.sent,.reply{stroke:#3e4347}</style>',
             f'<rect width="{w}" height="{height}" fill="white"/>',
             text(w/2,47,labels.get("title",graph["project_id"]+" 模块关系"),"header",55)]
    if graph["knowledge_gate"] != "passed":
        parts.append(text(w-120,49,"知识验收：待核","tiny"))
    parts.append('<g id="collaboration">')
    if not comm:
        parts.append(text(w/2,124,"本提交无协作记录" if graph["exchanges"] else "协作记录：未记录","note"))
    for i,(e,dst,r) in enumerate(comm):
        src=e["from_module"]; y=90+86*i
        left, right = w/2-464, w/2+264
        a,b=left+200,right
        title=f'{e["id"]}: {src} → {dst}'
        parts.extend((f'<rect class="card" x="{left:g}" y="{y}" width="200" height="66" rx="13"/>',
                      f'<rect class="card" x="{right:g}" y="{y}" width="200" height="66" rx="13"/>',
                      text(left+100,y+28,(owner(src)+" 负责人") if owner(src) else "未分配","person",20),
                      text(left+100,y+49,label(src),"tiny",28),
                      text(right+100,y+28,(owner(dst)+" 负责人") if owner(dst) else "未分配","person",20),
                      text(right+100,y+49,label(dst),"tiny",28),
                      line([(a,y+24),(b-7,y+24)],"sent",src,dst,title,exchange=e["id"],status=e["status"]),
                      text(w/2,y+16,{"question":"发询问单","review":"接口证据核验"}.get(e["kind"],"发变更单"),"note")))
        if r:
            reply_label={"accepted":"已签认","needs_change":"回复：需修改","unverified":"回复：待核"}[r["decision"]]
            parts.extend((line([(b,y+43),(a+7,y+43)],"reply",dst,src,title,exchange=e["id"],status=r["decision"]),
                          text(w/2,y+62,reply_label + (" · 已归档" if e["status"]=="closed_at_checkpoint" else " · 档案待同步" if e["status"]=="awaiting_current_profiles" else ""),"note")))
        else:
            parts.append(text(w/2,y+53,"待答复","note"))
    parts += ['</g>','<g id="source-dependencies">']
    for group in adjacency.values():
        for t, (src,dst,kind) in enumerate(group):
            y = oy+56+(t-(len(group)-1)/2)*19
            right = x[src]<x[dst]
            a,b=(x[src]+box,x[dst]-7) if right else (x[src],x[dst]+box+7)
            parts.append(line([(a,y),(b,y)],kind,src,dst,", ".join(sorted(static[src,dst,kind]))))
    for side, series in tracks.items():
        used = defaultdict(list)
        for i,(src,dst,kind) in enumerate(series):
            used[src].append(i); used[dst].append(i)
        for m, pins in used.items():
            def key(i):
                a,b,_=series[i]
                d=index[b if a==m else a]-index[m]
                return (d>0,-d,-i if d>0 else i)
            pins.sort(key=key)
        for i,(src,dst,kind) in enumerate(series):
            def pin(m):
                pack=used[m]
                return x[m]+box/2+(pack.index(i)-(len(pack)-1)/2)*min(26,150/max(1,len(pack)-1))
            a,b=pin(src),pin(dst)
            top_side=side=="top"
            start=oy if top_side else bottom
            track = oy-25-i*24 if top_side else bottom+25+i*24
            end = start-7 if top_side else start+7
            parts.append(line([(a,start),(a,track),(b,track),(b,end)],kind,src,dst,
                              ", ".join(sorted(static[src,dst,kind]))))
    parts += ['</g>','<g id="modules">']
    for m in order:
        node=nodes[m]; a=x[m]; mid=a+box/2; role=node.get("owner_role") or ""
        attrs=f'data-module="{esc(m,quote=True)}" data-owner-role="{esc(role,quote=True)}" data-parent="{esc(node["parent_id"] or "",quote=True)}"'
        parts += [f'<g {attrs}>',f'<rect class="card" x="{a:g}" y="{oy}" width="{box}" height="112" rx="17"/>',
                  text(mid,oy+43,label(m),"name",16)]
        sub = f"{owner(m)} 负责" if owner(m) else "未分配"
        if node["status"] in {"draft","stale"}:
            sub += " · " + ("待建档" if node["status"]=="draft" else "待复核")
        parts.append(text(mid,oy+72,sub,"note",24))
        if node["parent_id"] in modules:
            parts.append(text(mid,oy+95,"归属："+label(node["parent_id"]),"tiny",30))
        parts.append("</g>")
    parts.append('</g>')
    keys = [(k,n) for k,n in (("recorded","源码依赖"),("candidate","候选依赖"),("observed","探针实测"))
            if any(kind==k for _,_,kind in static)]
    for i,(kind,name) in enumerate(keys):
        start=w/2-90*len(keys)+180*i+24
        parts += [f'<path class="edge {kind}" d="M{start:g} {ley-4}h24"/>',
                  text(start+65,ley,name,"note")]
    parts.append('</svg>')
    return ("\n".join(parts)+"\n").encode("utf-8")


def svg_png(svg, renderer=None):
    """Explicit optional raster export; never turn a renderer error into apparent pass."""
    renderer = renderer or shutil.which("inkscape")
    if not renderer:
        raise ValueError("diagram PNG: Inkscape is unavailable; default SVG needs no renderer")
    with tempfile.TemporaryDirectory(prefix="knowledge-diagram-") as d:
        src, dst = Path(d)/"architecture.svg", Path(d)/"architecture.png"
        src.write_bytes(svg)
        try:
            job = subprocess.run([renderer, str(src), "--export-type=png",
                                  "--export-width=2880", f"--export-filename={dst}"],
                                 capture_output=True, timeout=60, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("diagram PNG: renderer timed out") from exc
        if job.returncode or not dst.is_file():
            raise ValueError("diagram PNG: Inkscape export failed")
        payload = dst.read_bytes()
        if not payload.startswith(b"\x89PNG\r\n\x1a\n") or len(payload) < 33:
            raise ValueError("diagram PNG: renderer did not write a PNG")
        return payload
