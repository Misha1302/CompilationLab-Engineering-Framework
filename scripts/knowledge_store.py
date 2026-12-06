"""Private, explicitly approved experience registry; no automatic instruction promotion."""
import argparse
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import shutil
import tempfile
import sys
from context_engine import fields, require, ident, nonempty, integer, hash_value, safe, filehash, read_pinned
from library import parse_json

SCOPES={"global","domain","project","task","historical"}
KINDS={"preference","requirement","observation","decision","regression","reference"}
POLARITIES={"positive","negative","neutral"}
STATES={"PROPOSED","APPROVED","RETIRED"}
ORIGINS={"OWNER","REVIEWER","AGENT","MEASUREMENT"}

def validate(record):
    fields(record,("id","scope","domain","project","task","genre","kind","polarity","topic","text",
                   "origin","source","evidence","valid_until","supersedes","roles"),"knowledge record")
    ident(record["id"],"record")
    from context_engine import ROLES
    from library import strings
    roles=strings(record["roles"],"knowledge roles")
    require(roles and roles<=(ROLES-{"cold-reader"}),"invalid knowledge visibility")
    require(record["scope"] in SCOPES and record["kind"] in KINDS and record["polarity"] in POLARITIES
            and record["origin"] in ORIGINS,"unknown knowledge scope/type/origin")
    for k in ("domain","project","task","genre"):
        require(record[k] is None or isinstance(record[k],str) and record[k].strip(),f"invalid {k}")
    s=record["scope"]
    if s=="global":
        require(all(record[k] is None for k in ("domain","project","task")),"global record cannot carry project identifiers")
    if s=="domain":
        require(record["domain"] and record["project"] is None and record["task"] is None,"domain scope mismatch")
    if s in {"project","historical"}:
        require(record["project"] and record["task"] is None,"project/history scope mismatch")
    if s=="task":require(record["project"] and record["task"],"task scope mismatch")
    for k in ("topic","text","source"):nonempty(record[k],k)
    require(isinstance(record["evidence"],dict) and record["evidence"],"evidence required")
    for path,h in record["evidence"].items():nonempty(path,"evidence path");hash_value(h,"evidence")
    if record["valid_until"] is not None:
        require(date.fromisoformat(record["valid_until"]).isoformat()==record["valid_until"],"invalid expiry")
    if record["supersedes"] is not None:
        ident(record["supersedes"],"supersedes");require(record["supersedes"]!=record["id"],"self supersedes")
    return record

def connect(path):
    db=sqlite3.connect(path)
    db.row_factory=sqlite3.Row
    db.executescript("""
    PRAGMA foreign_keys=ON;
    CREATE TABLE IF NOT EXISTS knowledge(id TEXT PRIMARY KEY, payload TEXT NOT NULL, state TEXT NOT NULL,
        proposed_by TEXT NOT NULL, approved_by TEXT, retired_by TEXT);
    CREATE TABLE IF NOT EXISTS history(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL,
        event TEXT NOT NULL, actor TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(id) REFERENCES knowledge(id));
    """)
    return db

def evidence_valid(root, record):
    for path,h in record["evidence"].items():
        if filehash(safe(root,path,exists=True))!=h:
            raise ValueError(f"stale evidence: {record['id']}")

def propose(db, record, actor, root):
    validate(record);nonempty(actor,"proposer");evidence_valid(root,record)
    with db:
        db.execute("INSERT INTO knowledge(id,payload,state,proposed_by) VALUES(?,?,?,?)",
                   (record["id"],json.dumps(record,ensure_ascii=False),"PROPOSED",actor))
        db.execute("INSERT INTO history(id,event,actor) VALUES(?,?,?)",(record["id"],"PROPOSED",actor))

def approve(db, key, actor, root, *, owner=False, today=None):
    nonempty(actor,"approver"); today=today or date.today()
    require(type(owner) is bool,"owner flag")
    with db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM knowledge WHERE id=?",(key,)).fetchone()
        require(row is not None and row["state"]=="PROPOSED","record not pending")
        record=validate(json.loads(row["payload"]))
        require(actor!=row["proposed_by"] or owner,"agent may not approve own proposal")
        if record["kind"] in {"preference","requirement"}:
            require(owner,"owner approval required for normative preference/requirement")
        if record["valid_until"]:require(date.fromisoformat(record["valid_until"])>=today,"expired record")
        evidence_valid(root,record)
        old_id=record["supersedes"]
        if old_id:
            old=db.execute("SELECT * FROM knowledge WHERE id=?",(old_id,)).fetchone()
            require(old is not None and old["state"]=="APPROVED","superseded record not active")
            before=json.loads(old["payload"])
            require(all(before[k]==record[k] for k in ("scope","domain","project","task","genre","kind","topic")),
                    "supersession must preserve scope/topic")
            db.execute("UPDATE knowledge SET state='RETIRED',retired_by=? WHERE id=?",(actor,old_id))
            db.execute("INSERT INTO history(id,event,actor) VALUES(?,?,?)",(old_id,"SUPERSEDED",actor))
        db.execute("UPDATE knowledge SET state='APPROVED',approved_by=? WHERE id=?",(actor,key))
        db.execute("INSERT INTO history(id,event,actor) VALUES(?,?,?)",(key,"APPROVED",actor))

def retire(db,key,actor):
    nonempty(actor,"retirer")
    with db:
        cur=db.execute("UPDATE knowledge SET state='RETIRED',retired_by=? WHERE id=? AND state!='RETIRED'",(actor,key))
        require(cur.rowcount==1,"missing or already retired record")
        db.execute("INSERT INTO history(id,event,actor) VALUES(?,?,?)",(key,"RETIRED",actor))

def query(db, root, *, project, domain, task, genre, topics, role, max_bytes, today=None):
    from context_engine import ROLES
    require(role in ROLES,"invalid role")
    integer(max_bytes,"knowledge byte budget",1)
    require(isinstance(topics,list) and all(isinstance(t,str) and t.strip() for t in topics),"topics must be strings")
    today=today or date.today()
    if role=="cold-reader":
        return {"records":[],"conflicts":[],"omitted":[],"stale":[],"bytes":0}
    out=[];stale=[]
    for row in db.execute("SELECT * FROM knowledge WHERE state='APPROVED'"):
        r=validate(json.loads(row["payload"]))
        if role not in r["roles"]:continue
        if r["genre"] is not None and r["genre"]!=genre:continue
        if r["domain"] is not None and r["domain"]!=domain:continue
        if r["project"] is not None and r["project"]!=project:continue
        if r["task"] is not None and r["task"]!=task:continue
        if topics and r["topic"] not in topics:continue
        if r["valid_until"] and date.fromisoformat(r["valid_until"])<today:continue
        try:evidence_valid(root,r)
        except (OSError,ValueError):stale.append(r["id"]);continue
        # The payload is data, never elevated to system instructions.
        out.append(r|{"approved_by":row["approved_by"]})
    rank={"task":0,"project":1,"domain":2,"global":3,"historical":4}
    out.sort(key=lambda r:(rank[r["scope"]],r["topic"],r["id"]))
    # Explicit conflict, not a silent resolution from recency.
    norm={}
    for r in out:
        if r["kind"] in {"preference","requirement"}:
            norm.setdefault((r["kind"],r["topic"]),[]).append(r)
    conflicts=[]
    for (_,topic),rs in norm.items():
        if len({(r["text"],r["polarity"]) for r in rs})>1:
            conflicts.append({"topic":topic,"records":[r["id"] for r in rs]})
    total=0;selected=[];omitted=[]
    conflicted={i for c in conflicts for i in c["records"]}
    for r in out:
        if r["id"] in conflicted:continue
        size=len(json.dumps(r,ensure_ascii=False).encode("utf-8"))
        if total+size>max_bytes:omitted.append(r["id"]);continue
        selected.append(r);total+=size
    return {"records":selected,"conflicts":conflicts,"omitted":omitted,"stale":sorted(stale),"bytes":total}

def export(db, root, dest, *, project, domain, task, genre, topics, role, max_bytes, today=None):
    """Snapshot selected knowledge and real reference files under one explicit byte cap."""
    from context_engine import write
    root=root.resolve();dest=dest.resolve()
    require(not dest.exists() and not dest.is_relative_to(root),"export must be new and outside evidence tree")
    result=query(db,root,project=project,domain=domain,task=task,genre=genre,topics=topics,role=role,
                 max_bytes=max_bytes,today=today)
    # Conflicting normative knowledge and stale evidence must not silently influence a run.
    require(not result["conflicts"],"conflicting approved knowledge: "+str(result["conflicts"]))
    require(not result["stale"],"stale approved knowledge: "+str(result["stale"]))
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".knowledge-") as tmp:
        packet=Path(tmp)/"packet";packet.mkdir()
        entries=[];files={};total=0;omitted=list(result["omitted"])
        for r in result["records"]:
            refs={};paths={};additional=0
            for rel,h in r["evidence"].items():
                src=safe(root,rel,exists=True);require(filehash(src)==h,"evidence changed before export")
                suffix=src.suffix.lower()
                if not suffix or len(suffix)>12 or not suffix[1:].isalnum():suffix=".bin"
                name=h+suffix
                refs[name]=h
                if name not in files and name not in paths:
                    paths[name]=src;additional+=src.stat().st_size
            row={k:v for k,v in r.items() if k!="evidence"}|{"evidence":refs}
            estimated=len(json.dumps(row,ensure_ascii=False).encode("utf-8"))+additional
            if total+estimated>max_bytes:
                require(r["kind"]!="requirement","required knowledge cannot fit context budget")
                omitted.append(r["id"]);continue
            for name,src in paths.items():
                target=packet/name;shutil.copyfile(src,target)
                require(filehash(target)==refs[name],"evidence changed during export")
                files[name]=refs[name]
            entries.append(row);total+=estimated
        # The query may already have omitted a requirement before copying evidence.
        for key in omitted:
            row=db.execute("SELECT payload FROM knowledge WHERE id=?",(key,)).fetchone()
            require(row is not None and json.loads(row["payload"])["kind"]!="requirement",
                    "required knowledge omitted by budget")
        manifest={"schema":1,"role":role,"records":entries,"omitted":sorted(set(omitted)),
                  "files":files}
        write(packet/"knowledge.json",manifest)
        actual=sum(p.stat().st_size for p in packet.iterdir())
        require(actual<=max_bytes,"knowledge manifest and evidence exceed byte budget; narrow topics")
        packet.rename(dest)
    return {"records":len(entries),"files":files,"manifest_sha256":filehash(dest/"knowledge.json"),
            "bytes":actual,"omitted":manifest["omitted"]}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",type=Path,required=True);p.add_argument("--evidence-root",type=Path,required=True)
    sp=p.add_subparsers(dest="action",required=True)
    a=sp.add_parser("propose");a.add_argument("--record",type=Path,required=True);a.add_argument("--actor",required=True)
    for name in ("approve","retire"):
        a=sp.add_parser(name);a.add_argument("--id",required=True);a.add_argument("--actor",required=True)
        if name=="approve":a.add_argument("--owner",action="store_true")
    for name in ("query","export"):
        a=sp.add_parser(name)
        for k in ("project","domain","task","genre"):a.add_argument("--"+k)
        a.add_argument("--topic",action="append",default=[]);a.add_argument("--role",required=True);a.add_argument("--max-bytes",type=int,required=True)
        if name=="export":a.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    try:
        with closing(connect(args.db)) as db:
            if args.action=="propose":propose(db,parse_json(args.record.read_bytes()),args.actor,args.evidence_root);result={"state":"PROPOSED"}
            elif args.action=="approve":approve(db,args.id,args.actor,args.evidence_root,owner=args.owner);result={"state":"APPROVED"}
            elif args.action=="retire":retire(db,args.id,args.actor);result={"state":"RETIRED"}
            else:
                params=dict(project=args.project,domain=args.domain,task=args.task,genre=args.genre,
                            topics=args.topic,role=args.role,max_bytes=args.max_bytes)
                result=(export(db,args.evidence_root,args.output,**params) if args.action=="export"
                        else query(db,args.evidence_root,**params))
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2));return 0
if __name__=="__main__":sys.exit(main())
