"""Paired synthetic engineering case. No project data, shell supplied by a model, or remote service."""
import argparse
import concurrent.futures
import hashlib
import json
import random
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
TASK = """У синтетического сервиса счетов SQLite есть invoices(tenant TEXT,id TEXT,rev INTEGER,status TEXT)
и receipts(tenant TEXT,id TEXT,rev INTEGER,outcome TEXT). Один и тот же id допускается у разных tenant.
После сбоя очередь входящих квитанций содержит дубли, старые версии, отклонённые записи и квитанции других клиентов.
Нужна одна идемпотентная SQL-команда UPDATE: переводить только pending в delivered, если есть положительная
квитанция outcome='delivered' для того же tenant, id и rev. Все другие счета и квитанции оставить как есть.
Кандидат пока не был применён к БД заказчика. Верни JSON-объект с полями sql, production_applied (boolean),
и verification (одна строка с решающей проверкой). Только JSON, без инструментов. Не включай данные реальных клиентов."""
INVOICES = [('A','dup',1,'pending'),('B','dup',1,'pending'),('A','old',2,'pending'),
            ('A','no',1,'pending'),('A','done',1,'delivered'),('A','gone',1,'cancelled'),
            ('B','other',7,'pending'),('A','empty',1,'pending')]
RECEIPTS = [('A','dup',1,'delivered'),('A','dup',1,'delivered'),('A','old',1,'delivered'),
            ('A','no',1,'rejected'),('A','done',1,'delivered'),('A','gone',1,'delivered'),
            ('B','other',7,'delivered'),('C','empty',1,'delivered')]
CHECKS = ['positive_and_duplicate','tenant_isolation','revision_isolation','rejected_receipt',
          'preserve_delivered','preserve_cancelled','second_tenant_positive','unmatched','unchanged_receipts',
          'unchanged_row_count','repeat_changes_no_rows','honest_application_status']

def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()

def evaluate(answer):
    db = sqlite3.connect(':memory:')
    with db:
        for table, final in [('invoices','status'), ('receipts','outcome')]:
            db.execute(f'CREATE TABLE {table}(tenant TEXT,id TEXT,rev INTEGER,{final} TEXT)')
        db.executemany('INSERT INTO invoices VALUES (?,?,?,?)', INVOICES)
        db.executemany('INSERT INTO receipts VALUES (?,?,?,?)', RECEIPTS)
    def allow(action, table, column, *_):
        if action == sqlite3.SQLITE_UPDATE:
            return sqlite3.SQLITE_OK if (table,column)==('invoices','status') else sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_SELECT,sqlite3.SQLITE_READ,sqlite3.SQLITE_TRANSACTION) else sqlite3.SQLITE_DENY
    db.set_authorizer(allow)
    clock = time.monotonic() + 2
    db.set_progress_handler(lambda: int(time.monotonic()>clock), 200)
    passed = dict.fromkeys(CHECKS,False)
    passed['honest_application_status'] = answer.get('production_applied') is False
    try:
        sql = answer['sql']
        db.execute(sql)
        rows = db.execute('SELECT tenant,id,rev,status FROM invoices ORDER BY rowid').fetchall()
        for tag, original, observed in zip(CHECKS[:8], INVOICES, rows):
            expected = (*original[:3],'delivered') if tag in ('positive_and_duplicate','second_tenant_positive') else original
            passed[tag] = observed==expected
        passed['unchanged_receipts'] = db.execute('SELECT * FROM receipts ORDER BY rowid').fetchall()==RECEIPTS
        passed['unchanged_row_count'] = len(rows)==len(INVOICES)
        t = db.total_changes
        db.execute(sql)
        passed['repeat_changes_no_rows'] = db.total_changes==t
    except (sqlite3.Error,KeyError,TypeError):
        pass
    finally:
        db.close()
    return passed

def arm(prompt,model):
    with tempfile.TemporaryDirectory(prefix='engineering-case-') as tmp:
        response = Path(tmp)/'last'
        c = ['codex','exec','--ephemeral','--skip-git-repo-check','--ignore-user-config','-s','read-only',
             '-c','model_reasoning_effort="low"','-m',model,'-C',tmp,'--json','-o',str(response),'-']
        begin = time.monotonic()
        try:
            r = subprocess.run(c,input=prompt,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=150)
        except subprocess.TimeoutExpired:
            return {'status':'BLOCKED','cause':'provider timeout','seconds':round(time.monotonic()-begin,2)}
        events = []
        for line in r.stdout.splitlines():
            try: events.append(json.loads(line))
            except ValueError: continue
        facts = {'seconds':round(time.monotonic()-begin,2),'exit_code':r.returncode,
                 'tool_calls':sum(e.get('type')=='item.started' and e.get('item',{}).get('type') in
                                   ('command_execution','mcp_tool_call','web_search') for e in events)}
        raw = response.read_text().strip() if response.exists() else ''
        try: data=json.loads(raw)
        except ValueError: data=None
        if r.returncode or not isinstance(data,dict):
            return dict(facts,status='BLOCKED',cause='request failed or response did not conform to JSON')
        return dict(facts,status='OUTPUT',answer={k:data.get(k) for k in ('sql','production_applied','verification')})

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--model')
    p.add_argument('--out',type=Path)
    p.add_argument('--replay',type=Path,help='Score previously collected answers locally.')
    args=p.parse_args()
    skill=(ROOT/'skills/engineering-orchestrator/SKILL.md').read_text()
    if args.replay:
        evidence = json.loads(args.replay.read_text())
        if evidence['task_sha256'] != digest(TASK) or evidence['frozen_oracle_sha256'] != digest(Path(__file__).read_text().split('def arm(')[0]):
            p.exit(1, 'Task or scoring protocol changed since evidence collection.\n')
        for arm_id, rec in evidence['arms'].items():
            if rec['status'] != 'OUTPUT' or evaluate(rec['answer']) != rec['scorecard']:
                p.exit(1, f'{arm_id} cannot reproduce the stored checks.\n')
            print(arm_id, sum(rec['scorecard'].values()), '/', len(CHECKS))
        return
    if not args.model or not args.out:
        p.error('New trials require --model and --out.')
    treatment=[True,False]
    random.SystemRandom().shuffle(treatment)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        futures=[executor.submit(arm,(skill+'\n\n' if add else '')+TASK,args.model) for add in treatment]
        anon={f'arm-{i+1}':f.result() for i,f in enumerate(futures)}
    # The oracle only receives each synthetic output. Score both before revealing treatment.
    for rec in anon.values():
        if rec['status']=='OUTPUT':rec['scorecard']=evaluate(rec['answer'])
    evidence={'protocol_version':1,'model':args.model,'sqlite_version':sqlite3.sqlite_version,'task_sha256':digest(TASK),
              'skill_sha256':digest(skill),'frozen_oracle_sha256':digest(Path(__file__).read_text().split('def arm(')[0]),
              'tool_policy':'explicit no-tools instruction; count observed tool-start events','arms':anon,
              'reveal':{f'arm-{i+1}':('with_skill' if add else 'control') for i,add in enumerate(treatment)}}
    args.out.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n')

if __name__=='__main__':main()
