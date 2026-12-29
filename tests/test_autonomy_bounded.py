"""Real CPC entry-point regressions for opt-in candidate-only byte edits."""
import base64
import json
import os
from pathlib import Path
from contextlib import closing
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from roadmap.implementation_handoff import MAX_FILE

CPC = Path(__file__).resolve().parents[1] / "cpc.py"
MODE = "bounded_hunks_v1"


class Flow(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = root / "source"
        self.repo.mkdir()
        self.state = root / "state"
        self.big = b"VALUE = 1\n" + b"# existing source comments\n" * 3804
        self.assertGreater(len(self.big), MAX_FILE)
        (self.repo / "big.py").write_bytes(self.big)
        (self.repo / "small.py").write_text("from big import VALUE\nRESULT = VALUE\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c","core.hooksPath=/dev/null","-c","user.name=Fixture",
                 "-c","user.email=local@localhost","commit","-qm","fixture")
        self.head = self.git("rev-parse","HEAD")
        self.index = (self.repo / ".git/index").read_bytes()

    def git(self,*v):
        return subprocess.check_output(["git","-C",str(self.repo),*v]).decode().strip()

    def cpc(self,*v,expected=0):
        r = subprocess.run([sys.executable,"-B",str(CPC),*map(str,v)],
                           cwd=self.state.parent,capture_output=True,timeout=20)
        self.assertEqual(r.returncode, expected, (r.stdout,r.stderr))
        return json.loads(r.stdout) if expected == 0 else r.stderr.decode()

    def tick(self,expected=0):
        return self.cpc("autonomy-tick","--state",self.state,expected=expected)

    def card(self,role,phase):
        return json.loads((self.state/"exchange"/role/"in"/(phase["job"]+".json")).read_bytes())

    def reply(self,card,v):
        r = {k:card[k] for k in ("role","job_id","epoch","revision")}
        r.update(schema="cpc.autonomy-result.v1",result=v)
        (self.state/"exchange"/card["role"]/"out"/(card["job_id"]+".json")).write_text(json.dumps(r))

    def plan(self,*,bounded=True,dual=False):
        ms=[dict(id="provider",paths=["big.py"],responsibility="Store a versioned value")]
        ts=[dict(id="a",module="provider",paths=["big.py"],depends_on=[],description="Update the value")]
        if bounded: ts[0].update(result_mode=MODE)
        links=[]
        if dual:
            ms.append(dict(id="consumer",paths=["small.py"],responsibility="Expose provider value"))
            ts.append(dict(id="b",module="consumer",paths=["small.py"],depends_on=["a"],description="Expose value"))
            links.append(dict(provider="provider",consumer="consumer",contract="Consume the committed provider value"))
        return dict(modules=ms,tasks=ts,links=links,unknowns=[])

    def start(self,*,allow=True,bounded=True,dual=False):
        x=self.cpc("autonomy-start","--repo",self.repo,"--state",self.state,
                   "--brief","Change a value in the offline fixture",*(["--allow-bounded-candidates"] if allow else []))
        job=self.card("planner",{"job":x["job_id"]})
        self.assertEqual("large_file_candidate_profile" in job["payload"]["planner_outcomes"],allow)
        self.reply(job,self.plan(bounded=bounded,dual=dual))
        return self.tick()

    def review(self,st):
        a=self.card("reviewer",st); scopes=a["payload"]["bounded_scopes"]
        self.assertEqual(scopes,[dict(task_id="a",path="big.py",base_blob=self.git("rev-parse","HEAD:big.py"))])
        return a, dict(decision="accept",plan_id=a["payload"]["plan_id"],unknowns=[],reason="Reviewed exact scope",
                       facts=[dict(path="big.py",line=1,message="The value is declared here")],
                       bounded_approvals=scopes)

    def worker(self,st):
        q=self.card("implementer",st)
        self.assertEqual(q["kind"],"implement_module_bounded_hunks")
        auth=q["payload"]["bounded_authority"]
        h=[dict(start_byte=8,old_b64="MQ==",new_b64="Mg==")]
        return q,auth|dict(hunks=h,summary="Change the integer value only")

    def test_single_bounded_role_then_exact_independent_examiner(self):
        a,r=self.review(self.start())
        self.reply(a,r)
        q,b=self.worker(self.tick())
        self.reply(q,b)
        stage=self.tick()
        self.assertEqual(stage["phase"],"examiner")
        exam=self.card("examiner",stage)
        p=exam["payload"]
        self.assertEqual(p["scoped_paths"],["big.py"])
        self.assertEqual(self.git("diff-tree","-r","--no-commit-id","--name-only",self.head,p["candidate_commit"]),"big.py")
        self.assertTrue(self.git("show",p["candidate_commit"]+":big.py").startswith("VALUE = 2\n"))
        self.reply(exam,dict(decision="pass",candidate_commit=p["candidate_commit"],
                   candidate_tree=p["candidate_tree"],evidence_id="fixture-independent",summary="Observed exact fixture content",
                   checks=[dict(id="value",passed=True)]))
        self.assertEqual(self.tick()["phase"],"accepted")
        with closing(sqlite3.connect(self.state/"autonomy.sqlite")) as c, c:
            s=json.loads(c.execute("SELECT body FROM pipeline").fetchone()[0])
        self.assertEqual(s["done"][0]["result_mode"],MODE)
        self.assertFalse(s["done"][0]["bounded_result"]["guarded_apply_admitted"])
        self.assertEqual((self.repo/"big.py").read_bytes(),self.big)
        self.assertEqual((self.repo/".git/index").read_bytes(),self.index)
        self.assertEqual(self.git("rev-parse","HEAD"),self.head)

    def test_bounded_provider_then_small_consumer_derives_official_tree(self):
        a,r=self.review(self.start(dual=True))
        self.reply(a,r)
        q,b=self.worker(self.tick())
        self.reply(q,b)
        st=self.tick()
        later=self.card("implementer",st)
        successor=later["payload"]
        self.assertEqual(later["kind"],"implement_module")
        self.assertNotIn("bounded_authority",successor)
        prev=successor["handoffs"][0]
        self.assertEqual(prev["provider_commit"],successor["candidate_commit"])
        self.assertEqual(prev["provider_tree"],successor["candidate_tree"])
        self.assertTrue(self.git("show",prev["provider_commit"]+":big.py").startswith("VALUE = 2\n"))
        self.reply(later,dict(candidate_commit=successor["candidate_commit"],candidate_tree=successor["candidate_tree"],
                              files=[dict(path="small.py",content_b64=base64.b64encode(b"from big import VALUE\nRESULT = VALUE*2\n").decode())],summary="Consume value"))
        done=self.tick()
        self.assertEqual(done["phase"],"examiner")
        self.assertEqual(self.git("rev-parse",done["candidate_commit"]+"^"),prev["provider_commit"])
        self.assertEqual(self.card("examiner",done)["payload"]["scoped_paths"],["big.py","small.py"])
        self.assertEqual(self.git("status","--porcelain"),"")

    def test_large_mode_requires_opt_in(self):
        result=self.start(allow=False)
        self.assertEqual(result["phase"],"planner")
        self.assertIn("correction",self.card("planner",result)["payload"])

    def test_legacy_size_limit_even_when_new_mode_enabled(self):
        result=self.start(bounded=False)
        self.assertEqual(result["phase"],"planner")
        self.assertIn("bounded ordinary tracked blob",self.card("planner",result)["payload"]["correction"]["reason"])

    def test_approved_plan_cannot_skip_or_forge_separate_review(self):
        a,r=self.review(self.start())
        wrong=r|{"bounded_approvals":[r["bounded_approvals"][0]|{"base_blob":"0"*40}]}
        self.reply(a,wrong)
        self.assertIn("explicitly approve",self.tick(expected=2))
        self.reply(a,{k:v for k,v in r.items() if k!="bounded_approvals"})
        self.assertIn("exact plan",self.tick(expected=2))
        self.reply(a,r|{"facts":[dict(path="small.py",line=1,message="Unrelated scope")]})
        self.assertIn("source citation",self.tick(expected=2))
        self.assertFalse(any((self.state/"exchange"/"implementer"/"in").iterdir()))

    def test_old_payload_stale_or_bad_hunk_never_advances(self):
        a,r=self.review(self.start())
        self.reply(a,r)
        q,b=self.worker(self.tick())
        old=dict(candidate_commit=b["candidate_commit"],candidate_tree=b["candidate_tree"],
                 files=[dict(path="big.py",content_b64=base64.b64encode(self.big).decode())],summary="old shape")
        cases=[(old,"authority mismatch"),(b|{"authorization_id":"old"},"authority mismatch"),
               (b|{"candidate_tree":"0"*40},"authority mismatch"),
               (b|{"path":"small.py"},"authority mismatch"),
               (b|{"hunks":[b["hunks"][0]|{"old_b64":"Mg=="}]},"old bytes mismatch"),
               (b|{"hunks":[b["hunks"][0]]*2},"order/range"),
               (b|{"hunks":[b["hunks"][0]|{"new_b64":"IQ=="}]},"not parseable Python"),
               (b|{"hunks":[dict(start_byte=0,old_b64="VkFMVUU=",new_b64=base64.b64encode(b"# coding: latin-1\nVALUE").decode())]},
                "alternate encoding")]
        original=set((self.repo/".git/objects").glob("??/*"))
        for bad,reason in cases:
            with self.subTest(reason=reason):
                self.reply(q,bad)
                self.assertIn(reason,self.tick(expected=2))
        self.assertEqual(original,set((self.repo/".git/objects").glob("??/*")))
        self.assertFalse(any((self.state/"exchange"/"examiner"/"in").iterdir()))

    def test_large_candidate_refused_when_lab_head_changes(self):
        a,r=self.review(self.start())
        self.reply(a,r); q,b=self.worker(self.tick())
        self.git("-c","core.hooksPath=/dev/null","-c","user.name=Fixture","-c","user.email=local@localhost","commit","--allow-empty","-qm","new revision")
        self.reply(q,b)
        self.assertIn("baseline or predecessor drift", self.tick(expected=2))


    @unittest.skipUnless(os.environ.get("CPC_RICH_BOUNDED_CONTROL"), "optional exact already-seen Rich control")
    def test_rich_original_100084_byte_source_via_formal_pipeline(self):
        original=Path(os.environ["CPC_RICH_BOUNDED_CONTROL"]).resolve()
        self.repo=self.state.parent/"rich-copy"
        subprocess.run(["git","-c","core.hooksPath=/dev/null","clone","-q","--no-hardlinks",str(original),str(self.repo)],
                       check=True,capture_output=True)
        pin="43d3b04725ab9731727fb1126e35980c62f32377"
        self.git("-c","core.hooksPath=/dev/null","checkout","--detach",pin)
        self.assertEqual(self.git("rev-parse","HEAD^{tree}"),"86b93c32dca669f15d87e873f558187a8cd8020a")
        path="rich/console.py"
        old_file=(self.repo/path).read_bytes()
        self.assertEqual(len(old_file),100084)
        index=(self.repo/".git/index").read_bytes()
        x=self.cpc("autonomy-start","--repo",self.repo,"--state",self.state,"--allow-bounded-candidates",
                   "--brief","Make a short ordinary documentation wording edit in the local export routine")
        a=self.card("planner",{"job":x["job_id"]})
        self.reply(a,dict(modules=[dict(id="export",paths=[path],responsibility="Record and export terminal text")],
                         links=[],unknowns=[],tasks=[dict(id="small-edit",module="export",paths=[path],depends_on=[],
                                                         description="Shorten one export docstring sentence",result_mode=MODE)]))
        a=self.card("reviewer",self.tick())
        self.reply(a,dict(decision="accept",plan_id=a["payload"]["plan_id"],unknowns=[],
                         facts=[dict(path=path,line=2200,message="HTML export entry point")],
                         reason="Exact reviewed file and wording-only intent",bounded_approvals=a["payload"]["bounded_scopes"]))
        w=self.card("implementer",self.tick())
        old=b"Generate HTML from console contents (requires record=True argument in constructor)."
        new=b"Generate HTML from recorded console contents (record=True is required)."
        self.reply(w,w["payload"]["bounded_authority"]|dict(summary="Shorten documentation wording",hunks=[
                   dict(start_byte=old_file.index(old),old_b64=base64.b64encode(old).decode(),new_b64=base64.b64encode(new).decode())]))
        z=self.tick()
        self.assertEqual(z["phase"],"examiner")
        candidate=subprocess.check_output(["git","-C",str(self.repo),"show",z["candidate_commit"]+":"+path])
        self.assertEqual(candidate,old_file.replace(old,new,1))
        self.assertEqual(self.git("rev-parse","HEAD"),pin)
        self.assertEqual((self.repo/path).read_bytes(),old_file)
        self.assertEqual((self.repo/".git/index").read_bytes(),index)
        self.assertEqual(self.git("status","--porcelain"),"")
