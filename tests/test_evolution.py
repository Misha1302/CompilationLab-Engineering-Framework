from copy import deepcopy
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"scripts"))
from evolution import evaluate
class EvolutionTests(unittest.TestCase):
    def setUp(self):
        self.p={"schema":1,"id":"new-rule","base_version":"old","candidate_version":"new","problem":"defect",
                "change":"change","falsifier":"fail","rollback":"revert","revisit_when":"holdout"}
        self.policy={"min_tasks":20,"min_acceptance_delta":1,"max_false_ready":0,"max_critical_unmet":0,
                     "max_cost_ratio":1,"max_human_ratio":1}
        def arm(n,cost):return {"assigned":30,"accepted":n,"false_ready":0,"final_reviewed":30,
                                "critical_unmet_reviewed":0,"cost_per_accepted_micros":cost,"totals":{"human_seconds":1000}}
        self.s={"versions":{"baseline":"none","current":"old","experimental":"new"},"set_kind":"holdout",
                "arms":{"baseline":arm(20,10),"current":arm(21,10),"experimental":arm(24,9)}}
    def test_review_ready_never_auto_approved(self):
        self.assertEqual(evaluate(self.p,self.s,self.policy)["state"],"REVIEW_READY")
    def test_open_development_and_unknown_cost_not_proof(self):
        self.s["set_kind"]="development";self.s["arms"]["experimental"]["cost_per_accepted_micros"]=None
        self.assertEqual(evaluate(self.p,self.s,self.policy)["state"],"INSUFFICIENT_EVIDENCE")
    def test_critical_defect_blocks(self):
        self.s["arms"]["experimental"]["false_ready"]=1
        self.assertEqual(evaluate(self.p,self.s,self.policy)["state"],"REJECTED_BY_POLICY")
    def test_wrong_version_rejected(self):
        self.s["versions"]["experimental"]="other"
        with self.assertRaises(ValueError):evaluate(self.p,self.s,self.policy)
if __name__=="__main__":unittest.main()
