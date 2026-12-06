from copy import deepcopy
from datetime import date
from pathlib import Path
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"scripts"))
from context_engine import build,filehash
from knowledge_store import connect,propose,approve,retire,query,export

class KnowledgeContextTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name);self.root=self.base/"private";self.root.mkdir()
        self.f=self.root/"sample.txt";self.f.write_text("owner observation")
        self.db=connect(self.base/"knowledge.sqlite");self.addCleanup(self.db.close)
        self.record={"id":"preference-one","scope":"project","domain":"design","project":"p1","task":None,
                     "genre":"pitch","kind":"preference","polarity":"negative","topic":"composition","text":"Avoid competing panels",
                     "origin":"OWNER","source":"owner feedback","evidence":{"sample.txt":filehash(self.f)},
                     "valid_until":None,"supersedes":None,"roles":["designer","author"]}
    def q(self,**kwargs):
        args={"project":"p1","domain":"design","task":"task1","genre":"pitch","topics":["composition"],"role":"designer","max_bytes":4096}|kwargs
        return query(self.db,self.root,**args)
    def add(self,r=None):
        r=r or self.record;propose(self.db,r,"agent",self.root);approve(self.db,r["id"],"owner",self.root,owner=True)
    def test_no_self_promotion_or_unapproved_preferences(self):
        propose(self.db,self.record,"agent",self.root)
        self.assertEqual(self.q()["records"],[])
        with self.assertRaises(ValueError):approve(self.db,self.record["id"],"agent",self.root)
        with self.assertRaisesRegex(ValueError,"owner approval"):approve(self.db,self.record["id"],"reviewer",self.root)
        approve(self.db,self.record["id"],"owner",self.root,owner=True)
        self.assertEqual(len(self.q()["records"]),1)
    def test_project_genre_and_blind_isolation(self):
        self.add()
        for args in ({"project":"p2"},{"genre":"dashboard"},{"domain":"teaching"},{"role":"cold-reader"},{"role":"researcher"}):
            self.assertEqual(self.q(**args)["records"],[])
        self.assertEqual(self.q()["records"][0]["polarity"],"negative")
    def test_conflict_requires_resolution(self):
        self.add();r=deepcopy(self.record);r.update(id="preference-two",text="Use competing panels",polarity="positive")
        self.add(r);out=self.q()
        self.assertEqual(out["records"],[]);self.assertEqual(out["conflicts"][0]["topic"],"composition")
    def test_supersession_and_history(self):
        self.add();r=deepcopy(self.record);r.update(id="preference-two",text="Use one main panel",supersedes=self.record["id"])
        self.add(r);self.assertEqual(self.q()["records"][0]["id"],r["id"])
        self.assertEqual(self.db.execute("SELECT state FROM knowledge WHERE id=?",(self.record["id"],)).fetchone()[0],"RETIRED")
        retire(self.db,r["id"],"owner");self.assertEqual(self.q()["records"],[])
    def test_expiry_staleness_and_budget(self):
        r=deepcopy(self.record);r["valid_until"]="2027-01-01"
        propose(self.db,r,"agent",self.root);approve(self.db,r["id"],"owner",self.root,owner=True,today=date(2026,12,7))
        self.assertEqual(self.q(today=date(2027,1,2))["records"],[])
        self.assertEqual(self.q(max_bytes=1,today=date(2026,12,7))["omitted"],[r["id"]])
        self.f.write_text("tampered")
        self.assertEqual(self.q(today=date(2026,12,7))["stale"],[r["id"]])
    def test_export_contains_actual_approved_reference(self):
        self.add()
        dest=self.base/"snapshot"
        r=export(self.db,self.root,dest,project="p1",domain="design",task="task1",genre="pitch",
                 topics=["composition"],role="designer",max_bytes=4096)
        self.assertEqual(r["records"],1)
        self.assertEqual(len(r["files"]),1)
        self.assertEqual((dest/next(iter(r["files"]))).read_text(),"owner observation")
        self.assertTrue((dest/"knowledge.json").is_file())
    def test_required_knowledge_not_silently_discarded(self):
        r=deepcopy(self.record);r["kind"]="requirement";self.add(r)
        with self.assertRaisesRegex(ValueError,"required knowledge"):
            export(self.db,self.root,self.base/"snapshot",project="p1",domain="design",task="task1",
                   genre="pitch",topics=["composition"],role="designer",max_bytes=100)

    def item(self,key,category,roles,required=True):
        return {"id":key,"category":category,"path":"sample.txt","sha256":filehash(self.f),"roles":roles,"required":required}
    def test_blind_packet_has_only_allowed_material(self):
        items=[self.item("aud","audience",["cold-reader"]),self.item("task","neutral-task",["cold-reader"]),
               self.item("artifact","artifact",["cold-reader"]),self.item("answer","oracle",["evaluator"])]
        out=build(self.root,items,"cold-reader",1000,self.base/"packet")
        self.assertEqual({x["id"] for x in out["items"]},{"aud","task","artifact"})
        self.assertFalse((self.base/"packet/answer.txt").exists())
    def test_blind_oracle_refused(self):
        with self.assertRaisesRegex(ValueError,"blind context"):
            build(self.root,[self.item("answer","oracle",["cold-reader"])],"cold-reader",1000,self.base/"packet")
    def test_required_context_never_truncated(self):
        with self.assertRaisesRegex(ValueError,"required context"):
            build(self.root,[self.item("task","task",["author"])],"author",1,self.base/"packet")
        out=build(self.root,[self.item("task","task",["author"],False)],"author",1,self.base/"packet")
        self.assertEqual(out["omitted_optional"],["task"])
    def test_path_escape_and_symlink_refused(self):
        i=self.item("task","task",["author"]);i["path"]="../outside"
        with self.assertRaises(ValueError):build(self.root,[i],"author",1000,self.base/"packet")
        (self.root/"link").symlink_to(self.f);i["path"]="link"
        with self.assertRaisesRegex(ValueError,"symlink"):build(self.root,[i],"author",1000,self.base/"packet")
if __name__=="__main__":unittest.main()
