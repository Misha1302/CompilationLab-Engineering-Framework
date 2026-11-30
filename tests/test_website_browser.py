"""Real Chromium: navigation, search, keyboard focus, narrow layout."""
import html
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

DOCS=Path(__file__).resolve().parents[1]/"docs"
CHROME=shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
DRIVER=r"""
function check(doc,narrow) {
    const w=doc.defaultView,$=id=>doc.getElementById(id);
    const assert=(v,m)=>{if(!v)throw Error(m);};
    assert(doc.querySelectorAll("main h1").length===1,"h1");
    assert(doc.documentElement.scrollWidth<=w.innerWidth+1,"horizontal overflow "+doc.documentElement.scrollWidth+"/"+w.innerWidth);
    if(narrow){
        assert(w.innerWidth<=360,"narrow viewport");
        $("nav-toggle").click();
        assert($("nav-toggle").getAttribute("aria-expanded")==="true","mobile open");
    }
    const input=$("doc-search");
    input.focus();assert(doc.activeElement===input,"focus");
    function search(q){input.value=q;input.dispatchEvent(new w.Event("input",{bubbles:true}));}
    search("M09");assert([...$("search-results").querySelectorAll("a")].some(a=>a.getAttribute("href")==="methods.html#M09"),"method search");
    search("production-critical");assert([...$("search-results").querySelectorAll("a")].some(a=>a.getAttribute("href")==="process.html#production-critical"),"profile search");
    search("xx-not-found-zz");assert($("search-results").children.length===0,"negative search");
    assert($("search-status").textContent==="Ничего не найдено","negative status");
    search("M06");input.dispatchEvent(new w.KeyboardEvent("keydown",{key:"Enter",bubbles:true,cancelable:true}));
    assert(doc.activeElement.tagName==="A","keyboard selection");
    input.dispatchEvent(new w.KeyboardEvent("keydown",{key:"Escape",bubbles:true,cancelable:true}));
    assert($("search-results").children.length===0,"clear search");
    assert(doc.querySelector('aside a[href="architecture.html"]'),"navigation");
    if(narrow){$("nav-toggle").click();assert($("nav-toggle").getAttribute("aria-expanded")==="false","mobile close");}
    return "viewport="+w.innerWidth+"; search/navigation passed";
}
window.addEventListener("load",()=>{
    const p=document.createElement("p");p.id="browser-test";
    try{const frame=document.getElementById("frame");p.textContent=check(frame?frame.contentDocument:document,!!frame);p.dataset.result="PASS";}
    catch(e){p.textContent=String(e);p.dataset.result="FAIL";}
    document.body.append(p);
});
"""
@unittest.skipUnless(CHROME,"Chromium not installed")
class WebsiteBrowser(unittest.TestCase):
    def test_desktop_and_mobile(self):
        css=(DOCS/"style.css").read_text(encoding="utf-8")
        js=(DOCS/"search.js").read_text(encoding="utf-8")
        for name in ("index.html","architecture.html","methods.html","process.html"):
            source=(DOCS/name).read_text(encoding="utf-8").replace('<link rel="stylesheet" href="style.css">','<style>'+css+'</style>').replace('<script defer src="search.js"></script>','')
            source=source.replace("</body>","<script>"+js+"</script></body>")
            desktop=source.replace("</body>","<script>"+DRIVER+"</script></body>")
            mobile='<!doctype html><html lang="ru"><meta charset="utf-8"><body style="margin:0"><iframe id="frame" style="width:360px;height:850px;border:0" srcdoc="'+html.escape(source,quote=True)+'"></iframe><script>'+DRIVER+'</script></body></html>'
            for mode,page in (("desktop",desktop),("mobile360",mobile)):
                with self.subTest(page=name,mode=mode), tempfile.TemporaryDirectory() as tmp:
                    f=Path(tmp)/"index.html";f.write_text(page,encoding="utf-8")
                    cmd=[CHROME,"--headless","--disable-gpu","--disable-dev-shm-usage","--disable-background-networking","--no-first-run","--window-size=1280,900","--user-data-dir="+str(Path(tmp)/"profile"),"--dump-dom",f.as_uri()]
                    if hasattr(os,"geteuid") and os.geteuid()==0:cmd.insert(1,"--no-sandbox")
                    result=subprocess.run(cmd,capture_output=True,text=True,timeout=45)
                    self.assertEqual(result.returncode,0,result.stderr[-2000:])
                    marker=re.search(r'<p id="browser-test" data-result="(PASS|FAIL)">(.*?)</p>',result.stdout,re.S)
                    self.assertIsNotNone(marker,"browser marker missing")
                    self.assertEqual(marker.group(1),"PASS",marker.group(2))
                    print("Browser",name,mode,marker.group(2))
