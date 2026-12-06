"""Actual subprocess execution, frozen handoff, restart and fail-closed controls."""
from copy import deepcopy
from contextlib import closing
from pathlib import Path
import json
import os
import sqlite3
import subprocess
import time
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from context_engine import filehash,write
from runtime import connect,initialize,step,status,validate,recover,consumed,reconcile_local,record_usage

ADAPTER = """
from pathlib import Path
import os,json,sys
i=Path(os.environ['CL_INPUT_DIR']);o=Path(os.environ['CL_OUTPUT_DIR'])
m=json.loads((i/'context.json').read_text())
assert 'SECRET_TEST_ENV' not in os.environ
if os.environ['CL_STEP_ID']=='first':
    (o/'result.txt').write_text((i/'brief.txt').read_text()+' created')
elif os.environ['CL_STEP_ID']=='second':
    (o/'result.txt').write_text((i/'previous.txt').read_text()+' reviewed')
elif os.environ['CL_STEP_ID']=='fail':
    sys.exit(7)
elif os.environ['CL_STEP_ID']=='slow':
    import time
    time.sleep(0.7)
    (o/'result.txt').write_text('slow complete')
elif os.environ['CL_STEP_ID']=='timeout':
    import time
    time.sleep(10)
    (o/'result.txt').write_text('must not appear')
elif os.environ['CL_STEP_ID']=='bad-output':
    (o/'extra.txt').write_text('unexpected')
else:
    (o/'result.txt').write_text('ok')
"""
def reserve(seconds=2,tokens=0,cost=0):
    return {"wall_seconds":seconds,"tokens":tokens,"cost_micros":cost}
def task(key,phase="brief",role="author",deps=(),inputs=(),**kwargs):
    return {"id":key,"phase":phase,"role":role,"principal":"author" if role=="author" else role,
            "session":"session-"+role,"adapter":"local","depends":list(deps),"inputs":list(inputs),
            "outputs":["result.txt"],"context_bytes":4096,"max_output_bytes":4096,
            "max_attempts":2,"reserve":reserve(),"retryable":True}|kwargs

class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name);self.root=self.base/"work";self.control=self.base/"control"
        self.root.mkdir();self.control.mkdir()
        (self.root/"brief.txt").write_text("goal")
        self.adapter=self.control/"adapter.py";self.adapter.write_text(ADAPTER)
        self.manifest={"schema":1,"work_id":"sample","level":"L1","currency":"RUB",
            "budget":reserve(20),"gate":None,"adapters":{"local":{"argv":[sys.executable,str(self.adapter)],
            "executable_sha256":filehash(Path(sys.executable)),"dependencies":{str(self.adapter):filehash(self.adapter)},
            "environment":[],"roles":["author","verifier","cold-reader","evaluator","release-auditor"],
            "kind":"local","limits_enforced":False}},
            "steps":[task("first",inputs=[{"id":"brief","category":"task","source":"initial","path":"brief.txt",
                       "sha256":filehash(self.root/"brief.txt"),"required":True}]),
                     task("second","verify","verifier",["first"],[{"id":"previous","category":"artifact","source":"first",
                         "path":"result.txt","sha256":None,"required":True}])]}
        self.pin="0"*64
    def open(self):
        db=connect(self.control/"runtime.sqlite");self.addCleanup(db.close)
        initialize(db,self.manifest,self.pin,self.root,self.control);return db
    def run_step(self,db):return step(db,self.manifest,self.root,self.control)
    def test_execution_restart_and_idempotent_completion(self):
        os.environ["SECRET_TEST_ENV"]="not forwarded";self.addCleanup(os.environ.pop,"SECRET_TEST_ENV",None)
        db=self.open();self.assertEqual(self.run_step(db)["state"],"SUCCEEDED")
        db=self.open();self.assertEqual(self.run_step(db)["state"],"SUCCEEDED")
        self.assertEqual((self.root/"outputs/second/result.txt").read_text(),"goal created reviewed")
        self.assertEqual(self.run_step(db)["reason"],"COMPLETE")
        self.assertTrue(status(db,self.manifest,self.root)["execution_complete"])
        self.assertEqual(consumed(db)["wall_seconds"],4)
    def test_modified_output_blocks_next_step(self):
        db=self.open();self.run_step(db)
        (self.root/"outputs/first/result.txt").write_text("tampered")
        with self.assertRaisesRegex(ValueError,"frozen output changed"):self.run_step(db)
        self.assertFalse((self.root/"outputs/second").exists())
    def test_initial_input_changed(self):
        db=self.open();(self.root/"brief.txt").write_text("changed")
        self.assertEqual(self.run_step(db)["state"],"FAILED")
        self.assertFalse((self.root/"outputs/first").exists())
    def test_budget_not_exceeded(self):
        self.manifest["budget"]=reserve(3);db=self.open()
        self.assertEqual(self.run_step(db)["state"],"SUCCEEDED")
        self.assertFalse(self.run_step(db)["executed"])
        self.assertEqual(consumed(db)["wall_seconds"],2)
    def test_retry_limit_and_charge(self):
        self.manifest["steps"]=[task("fail")]
        db=self.open()
        self.assertEqual(self.run_step(db)["state"],"FAILED")
        self.assertEqual(self.run_step(db)["state"],"FAILED")
        self.assertFalse(self.run_step(db)["executed"])
        self.assertEqual(consumed(db)["wall_seconds"],4)
    def test_undeclared_outputs_not_promoted(self):
        self.manifest["steps"]=[task("bad-output")]
        db=self.open();r=self.run_step(db);self.assertEqual(r["state"],"FAILED")
        self.assertIn("undeclared",r["detail"])
        self.assertFalse((self.root/"outputs/bad-output").exists())
    def test_dependency_hash_change(self):
        db=self.open();self.adapter.write_text(ADAPTER+"\n# changed")
        self.assertIn("dependency changed",self.run_step(db)["detail"])
    def test_interrupted_attempt_never_replayed(self):
        db=self.open()
        with db:db.execute("INSERT INTO attempts(step,number,state,started,reserve) VALUES(?,?,?,?,?)",
                           ("first",1,"RUNNING",1,json.dumps(reserve())))
        self.assertIn("unreconciled",self.run_step(db)["reason"])
        self.assertEqual(recover(db,"first","operator","inspected stopped process")["state"],"UNKNOWN")
        self.assertIn("unreconciled",self.run_step(db)["reason"])
        self.assertFalse((self.root/"outputs/first").exists())
    def test_manifest_pin_reuse_rejected(self):
        db=self.open()
        with self.assertRaisesRegex(ValueError,"another pinned manifest"):
            initialize(db,self.manifest,"1"*64,self.root,self.control)
    def test_author_reviewer_overlap_and_leak(self):
        m=deepcopy(self.manifest);m["steps"][1]["principal"]="author"
        with self.assertRaisesRegex(ValueError,"overlaps"):validate(m)
        m=deepcopy(self.manifest);s=m["steps"][1];s["role"]="cold-reader";s["inputs"][0]["category"]="oracle"
        with self.assertRaisesRegex(ValueError,"leaks"):validate(m)
    def test_cycles_and_untrusted_model_limits(self):
        m=deepcopy(self.manifest);m["steps"][0]["depends"]=["second"]
        with self.assertRaises(ValueError):validate(m)
        m=deepcopy(self.manifest);m["adapters"]["local"]["kind"]="model"
        with self.assertRaisesRegex(ValueError,"externally enforced"):validate(m)
    def test_l2_gate_blocks_phase_before_execution(self):
        self.manifest["level"]="L2"
        self.manifest["gate"]={"plan":"plan.json","plan_sha256":"a"*64,"report":"report.json"}
        self.manifest["steps"][1]["role"]="cold-reader"
        self.manifest["steps"][1]["phase"]="verify"
        db=self.open()
        self.assertEqual(self.run_step(db)["state"],"SUCCEEDED")
        self.assertIn("trusted approvals",self.run_step(db)["reason"])
        self.assertFalse((self.root/"outputs/second").exists())
        self.assertEqual(consumed(db)["wall_seconds"],2)
    def test_release_cannot_bypass_gate(self):
        m=deepcopy(self.manifest)
        m["steps"]=[task("publish","release","release-auditor",max_attempts=1,retryable=False)]
        with self.assertRaisesRegex(ValueError,"explicit gate"):validate(m)
    def test_pinned_knowledge_snapshot_copied(self):
        d=self.control/"snapshot";d.mkdir()
        f=d/"ref.txt";f.write_text("approved reference");h=filehash(f);f.rename(d/(h+".txt"))
        write(d/"knowledge.json",{"schema":1,"role":"author","records":[],"omitted":[],"files":{h+".txt":h}})
        self.manifest["steps"][0]["knowledge"]={"directory":"snapshot","manifest_sha256":filehash(d/"knowledge.json"),"max_bytes":4096}
        db=self.open();self.assertEqual(self.run_step(db)["state"],"SUCCEEDED")
        self.assertEqual((self.control/"runs/first/1/input/knowledge"/(h+".txt")).read_text(),"approved reference")
    def test_blind_reader_cannot_receive_knowledge(self):
        m=deepcopy(self.manifest);s=m["steps"][1];s["role"]="cold-reader"
        s["knowledge"]={"directory":"snapshot","manifest_sha256":"a"*64,"max_bytes":4096}
        with self.assertRaisesRegex(ValueError,"blind reader"):validate(m)
    def test_reconciled_safe_local_attempt_resumes_with_reservation(self):
        db=self.open()
        with db:db.execute("INSERT INTO attempts(step,number,state,started,reserve) VALUES(?,?,?,?,?)",
                           ("first",1,"RUNNING",1,json.dumps(reserve())))
        with self.assertRaises(ValueError):reconcile_local(db,self.manifest,self.root,"first","operator","checked",False)
        reconcile_local(db,self.manifest,self.root,"first","operator","stopped, no effects",True)
        result=self.run_step(db);self.assertEqual(result["attempt"],2);self.assertEqual(result["state"],"SUCCEEDED")
        self.assertEqual(consumed(db)["wall_seconds"],4)
    def test_actual_usage_unknown_and_overrun_blocks(self):
        db=self.open();self.run_step(db)
        self.assertIsNone(status(db,self.manifest,self.root)["actual_usage"]["cost_micros"])
        r={"schema":1,"work_id":"sample","step":"first","attempt":1,"tokens":1,
           "cost_micros":1,"currency":"RUB","source":"synthetic independent receipt"}
        self.assertTrue(record_usage(db,self.manifest,r,"1"*64)["overrun"])
        self.assertIn("overrun",self.run_step(db)["reason"])
        self.assertEqual(status(db,self.manifest,self.root)["actual_usage"]["cost_micros"],1)
    def test_real_gate_allows_next_phase_only_with_valid_approval(self):
        from quality_gate import STAGES,MINIMUM
        self.manifest["level"]="L2"
        self.manifest["steps"]=[self.manifest["steps"][0],task("semantic","semantics","author",["first"]),
                               task("cold","verify","cold-reader",["semantic"])]
        plan={"schema":1,"work_id":"sample","level":"L2","genre":"engineering",
              "authors":[{"principal":"author","session":"session-author"}],"stages":{}}
        for stage in STAGES:
            artifact="outputs/first/result.txt" if stage=="G0" else stage+".md"
            plan["stages"][stage]={"artifacts":[artifact],"checks":{key:{"mode":mode,"criterion":"Observe "+key}
                    for key,mode in MINIMUM[stage].items()}}
        pp=self.control/"plan.json";write(pp,plan);ph=filehash(pp)
        self.manifest["gate"]={"plan":"plan.json","plan_sha256":ph,"report":"report.json"}
        db=self.open();self.assertEqual(self.run_step(db)["state"],"SUCCEEDED")
        evidence=self.root/"evidence.txt";evidence.write_text("synthetic observation")
        receipt={"schema":1,"work_id":"sample","stage":"G0","check":"outcome-contract","plan_sha256":ph,
                 "status":"PASS","mode":"SELF_REVIEW","reviewer":{"principal":"author","session":"session-author"},
                 "context":"REVIEW","observation":"fixture","inputs":{"outputs/first/result.txt":filehash(self.root/"outputs/first/result.txt")},
                 "evidence":{"evidence.txt":filehash(evidence)}}
        rp=self.root/"receipt.json";write(rp,receipt);rh=filehash(rp)
        write(self.root/"report.json",{"schema":1,"work_id":"sample","checks":{"outcome-contract":{"receipt":"receipt.json","sha256":rh}},"open_blockers":[]})
        ap=self.control/"approvals.json";write(ap,{"schema":1,"work_id":"sample","plan_sha256":ph,"receipts":{"outcome-contract":rh},"open_blockers":[]})
        self.assertEqual(step(db,self.manifest,self.root,self.control,ap,"0"*64)["executed"],False)
        r=step(db,self.manifest,self.root,self.control,ap,filehash(ap))
        self.assertEqual(r["state"],"SUCCEEDED");self.assertEqual(r["step"],"semantic")
    def test_added_frozen_file_detected(self):
        db=self.open();self.run_step(db)
        (self.root/"outputs/first/extra.txt").write_text("unreviewed")
        with self.assertRaisesRegex(ValueError,"membership changed"):self.run_step(db)
    def test_timeout_kills_local_process_and_retains_budget(self):
        self.manifest["steps"]=[task("timeout",reserve=reserve(1))]
        db=self.open();r=self.run_step(db)
        self.assertEqual(r["state"],"FAILED");self.assertIn("timeout",r["detail"])
        self.assertEqual(consumed(db)["wall_seconds"],1)
        self.assertFalse((self.root/"outputs/timeout").exists())
    def test_external_effect_requires_release_phase(self):
        m=deepcopy(self.manifest);a=m["adapters"]["local"];a["kind"]="external";a["limits_enforced"]=True
        with self.assertRaisesRegex(ValueError,"requires release phase"):validate(m)
    def test_concurrent_coordinators_do_not_duplicate_invocation(self):
        self.manifest["steps"]=[task("slow")]
        p=self.control/"manifest.json";write(p,self.manifest)
        cmd=[sys.executable,str(ROOT/"scripts/runtime.py"),"--root",str(self.root),"--control",str(self.control),
             "--manifest",str(p),"--manifest-sha256",filehash(p),"step"]
        first=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                try:
                    with closing(sqlite3.connect(self.control/"runtime.sqlite")) as db:
                        if db.execute("SELECT COUNT(*) FROM attempts WHERE state='RUNNING'").fetchone()[0]:break
                except sqlite3.Error:pass
                time.sleep(.02)
            second=subprocess.run(cmd,capture_output=True,text=True,timeout=10)
            out=json.loads(second.stdout)
            self.assertFalse(out["executed"])
            # If first already completed, COMPLETE is also safe; otherwise the second is blocked.
            self.assertIn(out["reason"],("COMPLETE","unreconciled attempt; operator must inspect it"))
            stdout,stderr=first.communicate(timeout=10)
            self.assertEqual(first.returncode,0,stderr)
            with closing(sqlite3.connect(self.control/"runtime.sqlite")) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0],1)
        finally:
            if first.poll() is None:first.kill();first.wait()
    def test_adapter_in_author_workspace_rejected(self):
        m=deepcopy(self.manifest);f=self.root/"adapter.py";f.write_text(ADAPTER)
        m["adapters"]["local"]["dependencies"]={str(f):filehash(f)}
        db=connect(self.control/"other.sqlite");self.addCleanup(db.close)
        with self.assertRaisesRegex(ValueError,"author-controlled"):initialize(db,m,self.pin,self.root,self.control)

if __name__=="__main__":unittest.main()
