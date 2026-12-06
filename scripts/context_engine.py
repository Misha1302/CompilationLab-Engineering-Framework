"""Role-scoped context packets for a trusted coordinator, with explicit provenance."""
import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile
from library import parse_json

ROLES = {"coordinator", "researcher", "strategist", "designer", "author", "editor",
         "cold-reader", "verifier", "evaluator", "release-auditor"}
# Cold readers see only audience, neutral task and frozen artifacts; never the oracle,
# author explanation, preference history or previous reviews.
CATEGORIES = {"audience", "neutral-task", "artifact", "task", "requirement", "method",
              "source", "decision", "preference", "oracle", "author-notes", "review", "metrics"}
BLIND = {"audience", "neutral-task", "artifact"}
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,80}")
HEX = re.compile(r"[a-f0-9]{64}")

def require(ok, message):
    if not ok:
        raise ValueError(message)

def fields(value, keys, label):
    require(isinstance(value, dict) and set(value) == set(keys), f"{label}: unexpected fields")
    return value

def nonempty(value, label):
    require(isinstance(value, str) and value.strip(), f"{label}: empty value")
    return value

def integer(value, label, low=0):
    require(type(value) is int and value >= low, f"{label}: invalid integer")
    return value

def ident(value, label):
    require(isinstance(value,str) and ID.fullmatch(value),f"{label}: invalid id")
    return value

def hash_value(value, label):
    require(isinstance(value,str) and HEX.fullmatch(value),f"{label}: invalid SHA256")
    return value

def filehash(path):
    with path.open("rb") as f:
        h=sha256()
        for block in iter(lambda:f.read(65536),b""):h.update(block)
    return h.hexdigest()

def safe(root, rel, *, exists=False):
    nonempty(rel,"relative path")
    p=PurePosixPath(rel)
    require(not p.is_absolute() and p.as_posix()==rel and ".." not in p.parts
            and rel!="." and "\\" not in rel, f"invalid relative path: {rel}")
    root=root.resolve()
    target=root
    for part in p.parts:
        target=target/part
        require(not target.is_symlink(),f"symlink refused: {rel}")
    require(target.resolve().is_relative_to(root),f"path escape: {rel}")
    if exists:
        require(target.is_file(),f"missing file: {rel}")
    return target

def read_pinned(path, expected):
    hash_value(expected,"pin")
    raw=path.read_bytes()
    require(sha256(raw).hexdigest()==expected,"protected digest mismatch")
    return parse_json(raw)

def write(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")

def validate_item(item):
    fields(item,("id","category","path","sha256","roles","required"),"context item")
    ident(item["id"],"item")
    require(item["category"] in CATEGORIES,"unknown context category")
    nonempty(item["path"],"path")
    hash_value(item["sha256"],"context item")
    r=item["roles"]
    require(isinstance(r,list) and r and all(x in ROLES for x in r) and len(set(r))==len(r),"invalid context roles")
    require(type(item["required"]) is bool,"required must be boolean")
    if "cold-reader" in r:
        require(item["category"] in BLIND,"blind context must not contain answer/author context")
    return item

def build(root, items, role, max_bytes, dest):
    """Copy exact authorized files to a new packet. Required context never silently truncated."""
    require(role in ROLES,"unknown context role")
    integer(max_bytes,"context byte budget",1)
    root=root.resolve();dest=dest.resolve()
    require(not dest.exists(),"refusing to overwrite packet")
    require(not dest.is_relative_to(root),"packet must be outside source tree")
    require(isinstance(items,list),"context items must be array")
    ids=set();selected=[];omitted=[];total=0
    for item in items:
        validate_item(item)
        require(item["id"] not in ids,"duplicate context id")
        ids.add(item["id"])
        if role not in item["roles"]:
            continue
        selected.append(item)
    # Mandatory material has priority, then stable explicit manifest order.
    selected.sort(key=lambda i:not i["required"])
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".packet-") as tmp:
        packet=Path(tmp)/"packet";packet.mkdir()
        entries=[]
        for item in selected:
            path=safe(root,item["path"],exists=True)
            size=path.stat().st_size
            if size+total>max_bytes:
                require(not item["required"],f"required context exceeds budget: {item['id']}")
                omitted.append(item["id"]);continue
            require(filehash(path)==item["sha256"],f"stale context: {item['id']}")
            # Use explicit category/id, not private path or author's directory name.
            name=item["id"]+path.suffix
            require(re.fullmatch(r"[a-z0-9-]+(?:\.[A-Za-z0-9_-]+)?",name),"unsafe packet filename")
            copy=packet/name
            require(not copy.exists(),"packet filename collision")
            shutil.copyfile(path,copy)
            require(copy.stat().st_size==size and filehash(copy)==item["sha256"],"context changed during copy")
            total+=size
            entries.append({"id":item["id"],"category":item["category"],"file":name,"sha256":item["sha256"],"bytes":size})
        if role=="cold-reader":
            require({"audience","neutral-task","artifact"}<=set(x["category"] for x in entries),
                    "cold-reader needs audience, neutral task and frozen artifact")
        result={"schema":1,"role":role,"bytes":total,"items":entries,"omitted_optional":omitted}
        write(packet/"context.json",result)
        packet.rename(dest)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--manifest",type=Path,required=True)
    p.add_argument("--manifest-sha256",required=True)
    p.add_argument("--role",choices=sorted(ROLES),required=True)
    p.add_argument("--max-bytes",type=int,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    try:
        items=read_pinned(a.manifest,a.manifest_sha256)
        result=build(a.root,items,a.role,a.max_bytes,a.output)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2));return 0
if __name__=="__main__":sys.exit(main())
