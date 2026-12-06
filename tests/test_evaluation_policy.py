from copy import deepcopy
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"scripts"))
from evaluation_policy import calibrate,route_model,lower_wilson

class EvaluationPolicy(unittest.TestCase):
    def setUp(self):
        self.cases={"schema":1,"set_kind":"holdout","task_class":"design",
                    "cases":[{"id":"case-"+str(i),"artifact_sha256":f"{i:064x}",
                              "defect":i<20,"critical":i==0} for i in range(40)]}
        self.reviews={"schema":1,"task_class":"design","reviewer":"r","version":"v1","blind":True,
                      "cases_sha256":"a"*64,"results":{c["id"]:{"artifact_sha256":c["artifact_sha256"],
                      "verdict":"FOUND" if c["defect"] else "CLEAR","observation":"fixture"} for c in self.cases["cases"]}}
        self.policy={"min_positive":20,"min_negative":20,"min_sensitivity_lower":0.8,"max_false_positive_upper":0.2,
                     "max_abstention":0.05,"max_critical_misses":0}
        self.registry={"schema":1,"currency":"RUB","models":[self.model("cheap",10000),self.model("strong",20000)]}
        self.request={"task_class":"design","capabilities":["vision"],"min_trials":50,"min_acceptance_lower":0.8,
                      "max_critical_misses":0,"max_cost_per_accepted_micros":1000,"currency":"RUB",
                      "max_reserved_cost_micros":1000,"max_reserved_tokens":5000}
    def model(self,name,cost):
        return {"model":name,"version":"1","task_class":"design","capabilities":["vision"],"set_kind":"holdout",
                "evidence_sha256":"b"*64,"trials":100,"accepted":95,"critical_misses":0,"total_charge_micros":cost,
                "reserved_cost_micros":500,"reserved_tokens":2000,"limits_enforced":True}
    def test_perfect_calibration(self):
        r=calibrate(self.cases,self.reviews,self.policy);self.assertTrue(r["eligible"]);self.assertEqual(r["counts"]["tp"],20)
    def test_abstention_not_a_true_negative(self):
        self.reviews["results"]["case-0"]["verdict"]="UNKNOWN"
        r=calibrate(self.cases,self.reviews,self.policy)
        self.assertFalse(r["eligible"]);self.assertEqual(r["counts"]["critical_misses"],1);self.assertEqual(r["counts"]["unknown_positive"],1)
    def test_development_or_wrong_artifact(self):
        self.cases["set_kind"]="development";self.assertFalse(calibrate(self.cases,self.reviews,self.policy)["eligible"])
        self.reviews["results"]["case-0"]["artifact_sha256"]="f"*64
        with self.assertRaises(ValueError):calibrate(self.cases,self.reviews,self.policy)
    def test_select_least_cost_qualified(self):
        self.assertEqual(route_model(self.registry,self.request)["selected"]["model"],"cheap")
    def test_no_unknown_cost_fallback(self):
        self.registry["models"][0]["total_charge_micros"]=None
        self.registry["models"][1]["critical_misses"]=1
        self.assertIsNone(route_model(self.registry,self.request)["selected"])
    def test_model_capability_and_bound(self):
        self.registry["models"][0]["capabilities"]=[]
        self.registry["models"][1]["limits_enforced"]=False
        self.assertIsNone(route_model(self.registry,self.request)["selected"])
    def test_small_sample_does_not_establish_quality(self):
        for m in self.registry["models"]:m.update(trials=1,accepted=1)
        self.assertIsNone(route_model(self.registry,self.request)["selected"])
        self.assertLess(lower_wilson(1,1),0.3)
if __name__=="__main__":unittest.main()
