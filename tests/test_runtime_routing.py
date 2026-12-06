from pathlib import Path
import json
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"scripts"))
from route import route
from runtime import validate
class RuntimeRouting(unittest.TestCase):
    def test_domain_routes(self):
        for r,skill in (("visual-design","professional-design"),("education","educational-authoring"),("contest-authoring","competitive-programming-authoring"),("decision-review","engineering-orchestrator")):
            result=route(ROOT,r,["prototype"],[])
            self.assertEqual(result["skill"],skill)
            self.assertIn("outcome_quality",result)
            for k,v in result["runtime"].items():
                if k not in {"status","apply"}:self.assertTrue((ROOT/v).exists(),v)
    def test_existing_outcome_mode_does_not_activate_runtime(self):
        self.assertNotIn("runtime",route(ROOT,"presentation",["prototype"],[]))
        self.assertNotIn("runtime",route(ROOT,"feature",["prototype"],["experimental_outcome_quality"]))
        self.assertIn("runtime",route(ROOT,"feature",["prototype"],["experimental_runtime"]))
    def test_project_flag_and_manifest_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"project.json"
            p.write_text(json.dumps({"framework_version":(ROOT/"VERSION").read_text().strip(),"profiles":["prototype"],"flags":["experimental_runtime"]}))
            self.assertIn("runtime",route(ROOT,"feature",[],[],project_config=p))
        validate(json.loads((ROOT/"templates/runtime-knowledge/runtime-manifest.json").read_text()))
if __name__=="__main__":unittest.main()
