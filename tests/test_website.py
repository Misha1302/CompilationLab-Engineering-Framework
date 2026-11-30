"""Documentation acceptance: canonical registry coverage and all internal destinations."""
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, unquote
import json
import subprocess
import unittest
import re

ROOT=Path(__file__).resolve().parents[1]
DOCS=ROOT/"docs"
BASE="https://github.com/Misha1302/CompilationLab-Engineering-Framework/"
REF="c0cf728af261c886a458a4bab0130146851f8dab"
PAGES={"index.html","structure.html","architecture.html","methods.html","process.html","applications.html","verification.html"}

class Page(HTMLParser):
    def __init__(self,path):
        super().__init__()
        self.ids=[]
        self.links=[]
        self.h1=0
        self.feed(path.read_text(encoding="utf-8"))
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if "id" in a:self.ids.append(a["id"])
        if tag=="h1":self.h1+=1
        if tag in ("a","link") and "href" in a:self.links.append(a["href"])
        if tag=="script" and "src" in a:self.links.append(a["src"])

def records(name):return json.loads((ROOT/"registry"/name).read_text(encoding="utf-8"))

class Website(unittest.TestCase):
    def test_pages_links_and_resources(self):
        self.assertEqual({p.name for p in DOCS.glob("*.html")},PAGES)
        pages={name:Page(DOCS/name) for name in PAGES}
        for name,page in pages.items():
            self.assertEqual(page.h1,1,name)
            self.assertEqual(len(set(page.ids)),len(page.ids),name)
            for href in page.links:
                u=urlsplit(href)
                if not u.scheme and not u.netloc:
                    target=unquote(u.path) or name
                    self.assertTrue((DOCS/target).is_file(),(name,href))
                    if u.fragment:self.assertIn(unquote(u.fragment),pages[target].ids,(name,href))
                elif href.startswith(BASE+"blob/"+REF+"/"):
                    self.assertTrue((ROOT/unquote(href.split(REF+"/",1)[1])).is_file(),href)
                elif href.startswith(BASE+"tree/"+REF+"/"):
                    self.assertTrue((ROOT/unquote(href.split(REF+"/",1)[1])).is_dir(),href)
        self.assertTrue((DOCS/".nojekyll").is_file())
    def test_canonical_catalog_and_process(self):
        methods=Page(DOCS/"methods.html")
        process=Page(DOCS/"process.html")
        methods_text=(DOCS/"methods.html").read_text(encoding="utf-8")
        proc_text=(DOCS/"process.html").read_text(encoding="utf-8")
        import html
        for m in records("methods-a.json")+records("methods-b.json"):
            self.assertIn(m["id"],methods.ids)
            self.assertIn(BASE+"blob/"+REF+"/"+m["path"],methods.links)
            self.assertIn(html.escape(m["title"],quote=True),methods_text)
            for p in m["practices"]: self.assertIn(html.escape(p,quote=True).replace("&#x27;","&#39;"),methods_text)
        for registry in ("playbooks.json","profiles.json","skills.json"):
            for item in records(registry):
                self.assertIn(item["id"],process.ids)
                if "done" in item:self.assertIn(html.escape(item["done"],quote=True).replace("&#x27;","&#39;"),proc_text)
    def test_all_repository_directories(self):
        page=Page(DOCS/"structure.html")
        dirs={".github","docs","examples","foundations","methodologies","registry","research","schemas","scripts","skills","templates","tests"}
        for name in dirs:self.assertIn(BASE+"tree/"+REF+"/"+name,page.links)
        # A newly tracked top-level directory must be documented.
        result=subprocess.run(["git","ls-files"],cwd=ROOT,text=True,capture_output=True,check=True)
        actual={p.split("/",1)[0] for p in result.stdout.splitlines() if "/" in p}
        self.assertEqual(actual,dirs)
    def test_search_index_and_script(self):
        js=(DOCS/"search.js").read_text(encoding="utf-8")
        subprocess.run(["node","--check",str(DOCS/"search.js")],check=True)
        index=json.loads(re.search(r"const index=(.*?);\n",js).group(1))
        urls={row[0] for row in index}
        self.assertTrue(PAGES.issubset(urls))
        for u in urls:
            path,_,frag=u.partition("#")
            page=Page(DOCS/path)
            if frag:self.assertIn(frag,page.ids)
