"""Static website: links, canonical catalogue, and executable teaching model."""
from pathlib import Path
from html.parser import HTMLParser
import json
import re
import subprocess
import unittest

ROOT=Path(__file__).resolve().parents[1]
HTML=(ROOT/"docs/index.html").read_text(encoding="utf-8")
BASE="https://github.com/Misha1302/CompilationLab-Engineering-Framework/blob/6abbe6e32fac7d180d04c523a4d257a9476df61b/"

class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids=[]
        self.hrefs=[]
        self.external_scripts=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if "id" in a:self.ids.append(a["id"])
        if tag=="a" and "href" in a:self.hrefs.append(a["href"])
        if tag=="script" and "src" in a:self.external_scripts.append(a["src"])

class Website(unittest.TestCase):
    def test_links_and_catalog(self):
        p=Page()
        p.feed(HTML)
        self.assertEqual(len(p.ids),len(set(p.ids)))
        for href in p.hrefs:
            if href.startswith("#"):self.assertIn(href[1:],p.ids)
            elif href.startswith(BASE):self.assertTrue((ROOT/href[len(BASE):]).is_file(),href)
        for reg in ("methods-a.json","methods-b.json"):
            for method in json.loads((ROOT/"registry"/reg).read_text()):
                self.assertIn(BASE+method["path"],p.hrefs)
                self.assertIn(method["title"],HTML)
        self.assertFalse(p.external_scripts)
        self.assertTrue((ROOT/"docs/.nojekyll").is_file())
    def test_simulation_contract_and_negative_controls(self):
        model=re.search(r'<script id="model">(.*?)</script>',HTML,re.S).group(1)
        oracle={"normal":[1,1,""],"retry":[1,1,""],"failure":[0,0,"DatabaseError"],"conflict":[1,1,"Conflict"],"owner":[2,2,""],"boundary":[0,0,"ValueError"]}
        cases=[["safe",k,v] for k,v in oracle.items()]+[["naive","retry",[2,2,""]],["naive","failure",[1,0,"DatabaseError"]],["naive","conflict",[2,2,""]]]
        test="const assert=require('node:assert/strict');for(const [mode,scenario,want] of "+json.dumps(cases)+"){const r=simulate(mode,scenario);assert.deepEqual([r.orders,r.intents,r.error],want);}"
        subprocess.run(["node","-e",model+"\n"+test],check=True)
    def test_scripts_parse(self):
        for js in re.findall(r"<script(?: [^>]*)?>(.*?)</script>",HTML,re.S):
            subprocess.run(["node","--check","-"],input=js,text=True,check=True)
