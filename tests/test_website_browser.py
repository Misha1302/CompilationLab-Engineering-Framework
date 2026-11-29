"""Headless Chromium smoke test of the actual HTML, not a DOM mock."""
import html
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
PAGE=(ROOT/"docs/index.html").read_text(encoding="utf-8")
CHROME=shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
INSTRUMENTED=PAGE.replace("<body>","<body><script>window.__errors=[];addEventListener('error',e=>window.__errors.push(e.message));</script>",1)
DRIVER=r"""
function check(doc, narrow) {
    const w=doc.defaultView, $=id=>doc.getElementById(id);
    const assert=(cond,message)=>{if(!cond)throw Error(message);};
    const choose=(id,value)=>{$(id).value=value;$(id).dispatchEvent(new w.Event("change",{bubbles:true}));};
    assert(w.innerWidth>0,"invalid viewport");
    if(narrow)assert(w.innerWidth<=360,"mobile frame not narrow");
    assert(doc.documentElement.scrollWidth<=w.innerWidth+1,"horizontal overflow "+doc.documentElement.scrollWidth+"/"+w.innerWidth);
    assert(!$("run").disabled,"JS not initialized");
    $("run").click();assert($("order-count").textContent==="2","naive retry");
    assert($("result").textContent.includes("нарушен"),"naive verdict");
    choose("mode","safe");$("guess").value="1";$("run").click();
    assert($("order-count").textContent==="1"&&$("intent-count").textContent==="1","safe retry");
    assert($("result").textContent.includes("Прогноз верен"),"prediction feedback");
    for(const [scenario,orders,intents,error] of [["failure",0,0,"DatabaseError"],["conflict",1,1,"Conflict"],["owner",2,2,"нет"],["boundary",0,0,"ValueError"],["normal",1,1,"нет"]]){
        choose("scenario",scenario);$("run").click();
        assert($("order-count").textContent===String(orders)&&$("intent-count").textContent===String(intents),"counts "+scenario);
        assert($("result").textContent.includes(error)&&$("result").textContent.includes("соблюдён"),"verdict "+scenario);
    }
    $("reset").click();assert($("order-count").textContent==="—"&&$("events").children.length===0,"reset");
    $("run").focus();assert(doc.activeElement===$("run"),"button focus");
    const quiz=$("quiz"), submit=quiz.querySelector("button");
    submit.click();assert($("quiz-result").textContent==="Выберите ответ.","empty quiz");
    quiz.querySelector('[value="wrong"]').click();submit.click();assert($("quiz-result").textContent.includes("Не совсем"),"negative quiz");
    quiz.querySelector('[value="right"]').click();submit.click();assert($("quiz-result").textContent.startsWith("Верно"),"positive quiz");
    const search=$("search");const type=q=>{search.value=q;search.dispatchEvent(new w.Event("input",{bubbles:true}));};
    type("m09");assert(doc.querySelectorAll(".method:not([hidden])").length===1,"exact search");
    type("not-found");assert(doc.querySelectorAll(".method:not([hidden])").length===0,"empty search");
    type("");assert(doc.querySelectorAll(".method:not([hidden])").length===18,"reset search");
    choose("paid","6");choose("threshold","30");assert($("market-result").textContent.includes("достигнут."),"market boundary");
    choose("paid","5");assert($("market-result").textContent.includes("не достигнут."),"market negative");
    assert(w.__errors.length===0,"browser errors "+w.__errors.join(";"));
    return "viewport="+w.innerWidth+"; all interactions passed";
}
window.addEventListener("load",()=>{
    const marker=document.createElement("p");marker.id="browser-test";
    try{
        const frame=document.getElementById("test-frame");
        marker.dataset.result="PASS";marker.textContent=check(frame?frame.contentDocument:document,!!frame);
    }catch(error){marker.dataset.result="FAIL";marker.textContent=String(error);}
    document.body.append(marker);
});
"""
@unittest.skipUnless(CHROME,"Chromium not installed (browser checks not executed)")
class WebsiteBrowser(unittest.TestCase):
    def test_desktop_and_360px(self):
        desktop=INSTRUMENTED.replace("</body>","<script>"+DRIVER+"</script></body>")
        mobile='<!doctype html><html lang="ru"><meta charset="utf-8"><body style="margin:0"><iframe id="test-frame" style="width:360px;height:850px;border:0" srcdoc="'+html.escape(INSTRUMENTED,quote=True)+'"></iframe><script>'+DRIVER+'</script></body></html>'
        for name,source in (("desktop",desktop),("mobile360",mobile)):
            with self.subTest(viewport=name), tempfile.TemporaryDirectory() as tmp:
                folder=Path(tmp)
                page=folder/"index.html"
                page.write_text(source,encoding="utf-8")
                cmd=[CHROME,"--headless","--disable-gpu","--disable-dev-shm-usage","--disable-background-networking","--no-first-run","--window-size=1280,900","--user-data-dir="+str(folder/"profile"),"--dump-dom",page.as_uri()]
                if hasattr(os,"geteuid") and os.geteuid()==0:cmd.insert(1,"--no-sandbox")
                result=subprocess.run(cmd,capture_output=True,text=True,timeout=45)
                self.assertEqual(result.returncode,0,result.stderr[-2000:])
                marker=re.search(r'<p id="browser-test" data-result="(PASS|FAIL)">(.*?)</p>',result.stdout,re.S)
                self.assertIsNotNone(marker,"headless test marker missing")
                self.assertEqual(marker.group(1),"PASS",marker.group(2))
                print("Browser",name,marker.group(2))
