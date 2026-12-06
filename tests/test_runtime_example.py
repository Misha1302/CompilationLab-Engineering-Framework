from pathlib import Path
import json
import subprocess
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
class RuntimeExample(unittest.TestCase):
    def test_end_to_end_local_fixture(self):
        r=subprocess.run([sys.executable,str(ROOT/"examples/runtime/run.py")],capture_output=True,text=True,timeout=30)
        self.assertEqual(r.returncode,0,r.stderr)
        d=json.loads(r.stdout)
        self.assertTrue(d["execution"]["execution_complete"])
        self.assertTrue(d["observation"]["match"])
        self.assertEqual(d["knowledge_records"],1)
        self.assertIn("SELF_REVIEW",d["scope"])
if __name__=="__main__":unittest.main()
