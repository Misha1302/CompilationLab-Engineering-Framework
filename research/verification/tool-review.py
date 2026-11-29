"""Independent ordinary-use checks for another author's tools; all mutations are made to temporary copies."""
from datetime import date
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[2]
def cmd(*args):
    proc=subprocess.run([sys.executable,*map(str,args)],capture_output=True,text=True,cwd=ROOT,timeout=45)
    return proc.returncode,proc.stdout.strip()

def main():
    results={}
    def record(key, passed):
        results[key]=bool(passed)
    with tempfile.TemporaryDirectory() as tmp:
        workspace=Path(tmp)
        order=workspace/'order'
        shutil.copytree(ROOT/'examples/order',order)
        receipt=order/'receipt.json'
        tracefile=order/'trace.json'
        original=tracefile.read_bytes()
        producer=order/'run.py'
        validate=lambda:cmd('scripts/trace.py',order,tracefile)[0]
        record('producer_executed',cmd(producer,'--receipt',receipt)[0]==0)
        record('current_trace_valid',validate()==0)
        row=json.loads(original)
        row[0]['acceptance']='Three external recipients must acknowledge delivery.'
        tracefile.write_text(json.dumps(row))
        record('different_criterion_rejects_old_receipt',validate()!=0)
        row=json.loads(original)
        row[0]['test']['symbol']='Confirmation.setUp'
        tracefile.write_text(json.dumps(row))
        record('substituted_existing_symbol_rejects_old_receipt',validate()!=0)
        record('fixture_setup_is_not_an_executed_test',cmd(producer,'--receipt',receipt)[0]!=0)
        tracefile.write_bytes(original)
        saved=producer.read_bytes()
        producer.write_bytes(saved+b'\n# local mutation\n')
        record('changed_producer_rejects_old_receipt',validate()!=0)
        producer.write_bytes(saved)
        r=json.loads(receipt.read_text())
        r['executed_tests']=[]
        receipt.write_text(json.dumps(r))
        record('missing_execution_rejects_old_receipt',validate()!=0)
        record('fresh_execution_recovers_baseline',cmd(producer,'--receipt',receipt)[0]==0 and validate()==0)
        w=json.loads((ROOT/'templates/waiver.json').read_text())
        w.update(status='approved',effective='2026-01-01',expires='2026-01-10')
        wfile=workspace/'record.json'
        wfile.write_text(json.dumps(w))
        record('waiver_inside_window',cmd('scripts/waiver.py',wfile,'--on','2026-01-09')[0]==0)
        record('waiver_rejected_on_expiry',cmd('scripts/waiver.py',wfile,'--on','2026-01-10')[0]!=0)
        sample=workspace/'project';sample.mkdir()
        record('install_preview_leaves_project_empty',cmd('scripts/link_skills.py',sample,'engineering-orchestrator')[0]==0 and not list(sample.iterdir()))
        install=cmd('scripts/link_skills.py',sample,'engineering-orchestrator','--apply')[0]
        link=sample/'.agents/skills/engineering-orchestrator'
        record('install_selects_a_single_skill',install==0 and link.is_symlink() and (link/'SKILL.md').is_file() and len(list(link.parent.iterdir()))==1)
        record('repeat_install_succeeds',cmd('scripts/link_skills.py',sample,'engineering-orchestrator','--apply')[0]==0)
    paths=['scripts/trace.py','examples/order/run.py','scripts/waiver.py','scripts/link_skills.py']
    result={'date':str(date.today()),'execution':'isolated temporary copies; reviewer is separate from authors of traced components',
            'code_sha256':{f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in paths},'checks':results,
            'status':'PASS' if all(results.values()) else 'FAIL'}
    print(json.dumps(result,indent=2))
    return int(not all(results.values()))

if __name__=='__main__':sys.exit(main())
