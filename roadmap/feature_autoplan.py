"""Conservative Python change-localization planner, not a general NLP engine."""
import argparse
import ast
import collections
import json
from pathlib import Path, PurePosixPath
import re
import subprocess

STOP = set("""a an the all but though although otherwise experience improve its their ourselves more better easier before after otherwise be is add support to of on at for by with as that this it in from or and
must should so can need want change make keep remain behavior feature user users
output only new unchanged existing when if then into also return returns increase
show preserve expose optional option default produce allow without let use uses
provide require accepting accept validate report print include ensure records
formatting formatted result results independently document test tests""".split())
NONPROD = {"tests", "test", "testing", "docs", "doc", "examples", "benchmarks", "scripts"}


def words(value):
    value = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value)
    ts = re.findall(r"[a-z][a-z0-9]+", value.casefold())
    return {t[:-1] if len(t) > 4 and t.endswith("s") and not t.endswith("ss") else t
            for t in ts if t not in STOP}


def git(root, *cmd):
    return subprocess.run(["git", "-C", root, *cmd], check=True, capture_output=True).stdout


def tree(root, commit):
    if not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError("use full Git commit ID")
    if git(root, "rev-parse", commit + "^{commit}").decode().strip() != commit:
        raise ValueError("commit ID must name commit itself")
    result = {}
    for row in git(root, "ls-tree", "-rlz", commit).split(b"\0"):
        if not row:
            continue
        metadata, raw = row.split(b"\t", 1)
        mode, typ, oid, sz = metadata.decode().split()
        try:
            name = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        p = PurePosixPath(name)
        if (typ == "blob" and mode in {"100644", "100755"} and int(sz) <= 200000
            and p.suffix == ".py" and not set(p.parts[:-1]) & NONPROD
            and not p.name.startswith(("test_", ".")) and not p.name.endswith("_test.py")
            and all(not q.startswith(".") for q in p.parts)):
            result[name] = oid
    return result


def normalized_terms(value, vocabulary):
    pieces = words(value)
    known = sorted(vocabulary, key=lambda x: (-len(x), x))
    # Source compounds such as "batchsize" expose known query terms, but only
    # when the entire compound is explained by two or more terms.
    for token in tuple(pieces):
        for a in known:
            if len(a) >= 3 and token.startswith(a) and token[len(a):] in vocabulary and len(token[len(a):]) >= 3:
                pieces |= {a, token[len(a):]}
    return pieces


def anchors(parsed, prefix=""):
    for node in parsed.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = prefix + node.name
            yield node.lineno, name, ast.get_docstring(node) or ""
            if isinstance(node, ast.ClassDef):
                yield from anchors(node, name + ".")


def imports(parsed, filename):
    base = PurePosixPath(filename).with_suffix("").parts
    if base and base[0] == "src":
        base = base[1:]
    base = base[:-1]
    for node in ast.walk(parsed):
        if isinstance(node, ast.ImportFrom):
            parts = tuple((node.module or "").split(".")) if node.module else ()
            if node.level > len(base):
                continue
            prefix = (*base[:len(base) - node.level + 1], *parts) if node.level else parts
            if prefix: yield node.lineno, prefix
            for item in node.names:
                if prefix: yield node.lineno, (*prefix, item.name)
        elif isinstance(node, ast.Import):
            for item in node.names: yield node.lineno, tuple(item.name.split("."))


def make_plan(root, commit, scanner, requirement):
    allowed = tree(root, commit)
    analysis = scanner.get("analysis", scanner)
    if 'source_commit' in analysis and isinstance(analysis.get('modules'),dict):
        analysis={'commit':analysis['source_commit'],'modules':[
            {'paths':m['paths'],'owner_role':m['role']} for m in analysis['modules'].values()]}
    if analysis.get("base_commit", analysis.get("commit")) != commit:
        raise ValueError("scanner/base commit mismatch")
    modules = analysis["modules"]
    source = {}
    for m in modules:
        for path in m["paths"]:
            if path not in allowed:
                continue
            if path in source:
                raise ValueError("ambiguous module ownership")
            try:
                parsed = ast.parse(git(root, "cat-file", "blob", allowed[path]))
            except (UnicodeError, SyntaxError, ValueError):
                continue
            source[path] = (m["owner_role"], parsed)
    clauses = [x.strip() for x in re.split(r"[;\n]|(?<=[.!?])\s+(?=[A-Z])", requirement)
               if x.strip()]
    clauses = [x for x in clauses if not re.match(r"(?i)^(acceptance|examples?|tests?|documentation|docs)\b", x)]
    if not clauses or len(clauses) > 8:
        return {"status":"needs_review","unresolved":["empty or too many unstructured feature clauses"],"plan":None}

    guards = [x for x in clauses if re.match(
        r"(?i)^(?:(?:and )?keep |(?:the )?default .* (?:must stay|must remain|unchanged)|preserve )", x)]
    clauses = [x for x in clauses if x not in guards]
    if not clauses:
        return {"status":"needs_review","unresolved":["preservation constraints are not a feature"],"plan":None}
    hits, winners, unresolved = [], [], []
    for clause in clauses:
        terms = words(clause)
        explicit = set(re.findall(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+\b", clause))
        ranks = []
        for path, (role, parsed) in source.items():
            best = None
            module_terms = normalized_terms(PurePosixPath(path).stem, terms)
            for line, symbol, docs in anchors(parsed):
                direct = terms & normalized_terms(symbol, terms)
                corroborating = (terms & normalized_terms(docs, terms)) - direct
                surface = (terms & module_terms) - direct
                matched = direct | corroborating | surface
                exact = symbol in explicit
                if not exact and (len(matched) < 2 or not (direct or len(surface) >= 2 or len(corroborating) >= 3)):
                    continue
                score = len(direct) * 5 + len(surface) * 4 + min(len(corroborating), 5) + (50 if exact else 0)
                candidate = (score, -line, symbol, sorted(matched))
                if best is None or candidate > best: best = candidate
            if best:
                score, line, symbol, matched = best
                ranks.append(dict(path=path,role=role,line=-line,symbol=symbol,score=score,
                                  matched=matched,blob=allowed[path]))
        ranks.sort(key=lambda x: (-x["score"], x["path"]))
        hits.append({"clause":clause, "matches":ranks[:5]})
        if not ranks or (len(ranks) > 1 and ranks[0]["score"]-ranks[1]["score"] < 3):
            unresolved.append("no separated source anchor: " + clause)
        else:
            winners.append((clause, ranks[0]))
    by_role = collections.defaultdict(list)
    for clause, winner in winners: by_role[winner["role"]].append((clause,winner))
    report = dict(schema=1, commit=commit, method="bounded-python-ast-lexical-v4",
                  confidence="candidate only; scores are not probabilities",
                  hits=hits, preservation_constraints=guards, unresolved=unresolved, plan=None, handoff_evidence=None, status="needs_review")
    if unresolved: return report
    if len(by_role) == 1 and len({x["path"] for _,x in winners}) == 1:
        report["status"] = "single_module"
        report["single_module_candidate"] = {**winners[0][1], "reason":"; ".join(x for x,_ in winners)}
        return report
    if len(by_role) != 2 or any(len({w["path"] for _,w in v}) != 1 for v in by_role.values()):
        unresolved.append("require exactly two clearly localized production module roles for the feature gate")
        return report
    links = []
    for left in by_role.values():
        for right in by_role.values():
            if left is right: continue
            left_w, right_w = left[0][1], right[0][1]
            provider = PurePosixPath(left_w["path"]).with_suffix("").parts
            provider = provider[1:] if provider[0]=="src" else provider
            if provider[-1]=="__init__": provider=provider[:-1]
            if provider:
                for line, name in imports(source[right_w["path"]][1], right_w["path"]):
                    if name == provider:
                        links.append((left,right,line))
                        break
    shared = set.intersection(*(words(" ".join(x for x,_ in v)) for v in by_role.values()))
    if len(links) != 1 or not shared:
        unresolved.append("no unique directed import plus shared requirement terms; do not force a handoff")
        return report
    left, right, line = links[0]
    aw, bw = left[0][1],right[0][1]
    report.update(status="candidate_plan",handoff_evidence={"provider_blob":aw["blob"],"consumer_blob":bw["blob"],
                                                           "consumer_line":line,"shared_terms":sorted(shared)},
                  plan={"assignments":[dict(role=w["role"],path=w["path"],line=w["line"],
                                           reason="; ".join(x for x,_ in group))
                                       for group,w in ((left,aw),(right,bw))],
                        "handoff":{"from":aw["role"],"to":bw["role"],
                                   "interface":f"Existing import {bw['path']}:{line} -> {aw['path']}; confirm shared behavior: " + ", ".join(sorted(shared)),
                                   "acceptance":requirement}})
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("repo","commit","scan","requirement"): p.add_argument("--"+arg,required=True)
    a=p.parse_args()
    try:
        req=Path(a.requirement).read_text(encoding="utf-8")
        if not 1 <= len(req) <= 4000: raise ValueError("requirement size must be 1–4000")
        out=make_plan(a.repo,a.commit,json.loads(Path(a.scan).read_text()),req)
    except (KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as e:
        p.exit(2, f"cannot plan: {e}\n")
    print(json.dumps(out,ensure_ascii=False,indent=2))
    return 2 if out["plan"] is None and out["status"] != "single_module" else 0


if __name__=="__main__": raise SystemExit(main())
