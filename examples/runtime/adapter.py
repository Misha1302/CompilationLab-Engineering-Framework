"""Deterministic, local demonstration. Not an LLM or independent human reviewer."""
from pathlib import Path
import json
import os

source=Path(os.environ["CL_INPUT_DIR"])
out=Path(os.environ["CL_OUTPUT_DIR"])
role=json.loads((source/"context.json").read_text())["role"]
if role=="author":
    task=json.loads((source/"task.json").read_text())
    knowledge=json.loads((source/"knowledge"/"knowledge.json").read_text())
    reference=next(iter(knowledge["files"]))
    assert (source/"knowledge"/reference).read_text()=="Show the computation before the result.\n"
    a,b=task["a"],task["b"]
    (out/"answer.txt").write_text(f"{a} + {b} = {a+b}\n",encoding="utf-8")
elif role=="verifier":
    task=json.loads((source/"task.json").read_text())
    actual=(source/"artifact.txt").read_text().strip()
    expected=f"{task['a']} + {task['b']} = {task['a']+task['b']}"
    assert actual==expected
    assert not (source/"knowledge").exists()
    (out/"observation.json").write_text(json.dumps({"actual":actual,"expected":expected,"match":True})+"\n")
else:
    raise RuntimeError("unapproved demonstration role")
