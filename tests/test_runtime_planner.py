from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"scripts"))
from runtime_planner import propose
class RuntimePlannerTests(unittest.TestCase):
    def req(self,level="L2",book="presentation"):
        return {"task":"pitch","playbook":book,"profiles":["prototype"],"flags":[],"level":level,"role_policies":{}}
    def test_visual_and_blind_roles(self):
        r=propose(ROOT,self.req())
        self.assertEqual(r["status"],"PROPOSED")
        self.assertTrue(any(x["job"]=="independent-visual-review" for x in r["jobs"]))
        self.assertTrue(any(x["role"]=="cold-reader" and x["context_policy"]=="BLIND" for x in r["jobs"]))
        self.assertEqual(r["unassigned"],len(r["jobs"]))
    def test_small_task_no_full_workflow(self):
        r=propose(ROOT,self.req("L0","bug"))
        self.assertEqual(len(r["jobs"]),2)
        self.assertFalse(any(x["phase"]=="concept" for x in r["jobs"]))
    def test_l3_includes_critical_check(self):
        self.assertTrue(any(x["job"]=="critical-risk" for x in propose(ROOT,self.req("L3"))["jobs"]))
if __name__=="__main__":unittest.main()
