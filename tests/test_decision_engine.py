from pathlib import Path
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"scripts"))
from decision_engine import assess
from context_engine import filehash
class DecisionTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        f=self.root/"data.txt";f.write_text("measured fixture");self.e={"data.txt":filehash(f)}
        self.p={"schema":1,"id":"choose","question":"Which option?","owner":"owner","reversibility":"MEDIUM",
                "non_goals":[],"assumptions":[],"revisit_when":"New evidence",
                "options":[{"id":k,"description":k,"baseline":k=="old","falsifier":"test","rollback":"restore"} for k in ("old","new","other")],
                "constraints":[{"id":"risk","unit":"count","op":"<=","threshold":0}],
                "objectives":[{"id":"cost","unit":"RUB","direction":"min"},{"id":"time","unit":"s","direction":"min"}]}
        self.o={"schema":1,"decision_id":"choose","plan_sha256":"a"*64,
                "options":{k:{"risk":self.v(0,"count"),"cost":self.v(c,"RUB"),"time":self.v(t,"s")} for k,c,t in (("old",10,10),("new",5,8),("other",9,4))}}
    def v(self,x,u):return {"value":x,"unit":u,"evidence":self.e,"kind":"OBSERVED","observation":"fixture"}
    def test_pareto_without_fake_aggregate(self):
        r=assess(self.p,self.o,self.root);self.assertEqual(r["state"],"OPTIONS_READY");self.assertEqual(set(r["pareto_frontier"]),{"new","other"})
    def test_hypothesis_cannot_pass_hard_constraint(self):
        self.o["options"]["new"]["risk"]["kind"]="HYPOTHESIS"
        r=assess(self.p,self.o,self.root);self.assertEqual(r["state"],"EXPERIMENT_REQUIRED");self.assertNotIn("new",r["eligible"])
    def test_failed_constraint_cannot_be_compensated(self):
        self.o["options"]["new"]["risk"]["value"]=1
        self.assertNotIn("new",assess(self.p,self.o,self.root)["eligible"])
    def test_unit_mismatch_and_changed_evidence(self):
        self.o["options"]["new"]["risk"]["unit"]="USD"
        with self.assertRaises(ValueError):assess(self.p,self.o,self.root)
        self.o["options"]["new"]["risk"]["unit"]="count";(self.root/"data.txt").write_text("modified")
        with self.assertRaisesRegex(ValueError,"stale evidence"):assess(self.p,self.o,self.root)
if __name__=="__main__":unittest.main()
