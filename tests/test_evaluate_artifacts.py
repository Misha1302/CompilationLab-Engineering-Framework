"""Mechanics of a three-arm blinded artifact trial; not an LLM quality experiment."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from evaluate_artifacts import assign, prepare, score, budget, filehash, write, cases_from

class ArtifactTrials(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.casefile=self.root/"cases.json"
        write(self.casefile,{"schema":1,"set_kind":"development","cases":[{"id":"sample","genre":"text","task":"Write instruction.",
              "criteria":[{"id":"mechanism","criterion":"Reader finds how to proceed","critical":True}]}]})
        self.plan=self.root/"private.json"
        self.data=assign(self.casefile,1,"model","base","current","experiment","EUR")
        write(self.plan,self.data);self.plan_hash=filehash(self.plan)
        self.runs=self.root/"runs";self.runs.mkdir()
        self.by_arm={}
        for row in self.data["assignments"]:
            b=row["blind_id"]; self.by_arm[row["arm"]]=b
            d=self.runs/b;d.mkdir()
            write(d/"metrics.json",{"status":"COMPLETED","claimed_ready":True,"attempts":2,
                "milliseconds":1000,"charge_micros":5,"human_seconds":60})
            for phase in ("first","final"):
                (d/phase).mkdir();(d/phase/"artifact.txt").write_text("actual synthetic test artifact "+phase)
        self.packet=self.root/"packet";self.ledger=self.root/"private-ledger.json"
        self.review=self.root/"review.json"

    def snapshot(self):
        self.hashes=prepare(self.casefile,self.plan,self.plan_hash,self.runs,self.packet,self.ledger)
        data=json.loads((self.packet/"rubrics.json").read_text())
        self.review_data={"schema":1,"packet_sha256":self.hashes["packet_sha256"],"reviewer":"synthetic-reviewer","blind":True,"results":{}}
        for e in data["entries"]:
            self.review_data["results"][e["blind_id"]]={p:{"artifact_hashes":h,
              "criteria":{"mechanism":{"verdict":"PASS","observation":"synthetic test observation"}}} for p,h in e["artifacts"].items()}

    def evaluate(self):
        write(self.review,self.review_data)
        return score(self.casefile,self.plan,self.plan_hash,self.runs,self.packet,self.hashes["packet_sha256"],
                     self.ledger,self.hashes["ledger_sha256"],self.review,filehash(self.review))

    def test_blind_packet_and_noncompensatory_score(self):
        self.snapshot()
        self.assertNotIn('"arm"',(self.packet/"rubrics.json").read_text())
        self.assertNotIn('"versions"',(self.packet/"rubrics.json").read_text())
        self.assertFalse(any(p.name=="metrics.json" for p in self.packet.rglob("*")))
        self.review_data["results"][self.by_arm["current"]]["final"]["criteria"]["mechanism"]["verdict"]="FAIL"
        result=self.evaluate()
        self.assertEqual(result["arms"]["current"]["accepted"],0)
        self.assertEqual(result["arms"]["current"]["false_ready"],1)
        self.assertEqual(result["arms"]["experimental"]["accepted"],1)
        self.assertEqual(result["experimental_vs"]["current"]["accepted_wins"],1)

    def test_missing_criterion_rejected(self):
        self.snapshot()
        self.review_data["results"][self.by_arm["current"]]["final"]["criteria"]={}
        with self.assertRaises(ValueError):self.evaluate()

    def test_changed_packet_rejected(self):
        self.snapshot()
        (self.packet/self.by_arm["current"]/"final/artifact.txt").write_text("changed")
        with self.assertRaisesRegex(ValueError,"packet artifact changed"):self.evaluate()

    def test_changed_original_rejected(self):
        self.snapshot()
        (self.runs/self.by_arm["current"]/"final/artifact.txt").write_text("changed")
        with self.assertRaisesRegex(ValueError,"original artifact changed"):self.evaluate()

    def test_changed_cost_rejected(self):
        self.snapshot()
        p=self.runs/self.by_arm["current"]/"metrics.json";m=json.loads(p.read_text());m["charge_micros"]=0;write(p,m)
        with self.assertRaisesRegex(ValueError,"run metrics changed"):self.evaluate()

    def test_unknown_cost_not_zero(self):
        p=self.runs/self.by_arm["current"]/"metrics.json";m=json.loads(p.read_text());m["charge_micros"]=None;write(p,m)
        self.snapshot();result=self.evaluate()
        self.assertIsNone(result["arms"]["current"]["totals"]["charge_micros"])
        self.assertIsNone(result["arms"]["current"]["cost_per_accepted_micros"])

    def test_blocked_run_remains_denominator(self):
        import shutil
        d=self.runs/self.by_arm["baseline"]
        for phase in ("first","final"):shutil.rmtree(d/phase)
        write(d/"metrics.json",{"status":"BLOCKED","claimed_ready":False,"attempts":0,
                "milliseconds":0,"charge_micros":None,"human_seconds":None})
        self.snapshot();result=self.evaluate()
        self.assertEqual(result["arms"]["baseline"]["assigned"],1)
        self.assertEqual(result["arms"]["baseline"]["accepted"],0)
        self.assertEqual(result["arms"]["baseline"]["final_reviewed"],0)

    def test_duplicate_assignment(self):
        self.data["assignments"][0]["blind_id"]=self.data["assignments"][1]["blind_id"]
        write(self.plan,self.data);self.plan_hash=filehash(self.plan)
        with self.assertRaises(ValueError):self.snapshot()

    def test_artifact_symlink_refused(self):
        p=self.runs/self.by_arm["current"]/"final/link.txt"
        p.symlink_to(self.casefile)
        with self.assertRaisesRegex(ValueError,"symlink"):self.snapshot()

    def test_budget_counts_three_arms(self):
        self.assertFalse(budget(30,2,5,899)["fits_declared_caps"])
        self.assertEqual(budget(30,2,5,900)["upper_micros"],900)
        with self.assertRaises(ValueError):budget(30,2,None,900)

    def test_development_suite_has_thirty_tasks(self):
        kind,cases=cases_from(ROOT/"research/verification/outcome-quality-cases.json")
        self.assertEqual(kind,"development")
        self.assertEqual(len(cases),30)
        for genre in ("presentation","interface","research","text","engineering"):
            self.assertEqual(sum(c["genre"]==genre for c in cases.values()),6)

if __name__=="__main__":unittest.main()
