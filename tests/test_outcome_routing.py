"""Experimental routing preserves old consumer behavior."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from route import route
from quality_gate import validate_plan
class OutcomeRouting(unittest.TestCase):
    def test_explicit_routes(self):
        for name,skill in (("presentation","presentation-authoring"),("authored-content","authored-content"),("outcome-quality","engineering-orchestrator")):
            r=route(ROOT,name,["prototype"],[])
            self.assertEqual(r["skill"],skill)
            self.assertEqual(r["outcome_quality"]["status"],"experimental")
            for key in ("protocol","gate","step","templates","pilot"):
                self.assertTrue((ROOT/r["outcome_quality"][key]).exists())
    def test_legacy_and_optin(self):
        legacy=route(ROOT,"feature",["prototype"],[])
        new=route(ROOT,"feature",["prototype"],["experimental_outcome_quality"])
        self.assertNotIn("outcome_quality",legacy)
        self.assertEqual({k:v for k,v in new.items() if k!="outcome_quality"},legacy)
    def test_project_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"project.json"
            p.write_text(json.dumps({"framework_version":(ROOT/"VERSION").read_text().strip(),"profiles":["prototype"],"flags":["experimental_outcome_quality"]}))
            self.assertIn("outcome_quality",route(ROOT,"bug",[],[],project_config=p))
    def test_plan_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan=json.loads((ROOT/"templates/outcome-quality/plan.json").read_text())
            validate_plan(plan,Path(tmp))
if __name__=="__main__":unittest.main()
