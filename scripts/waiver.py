"""Check the scope and lifetime of a proposed exception; approval authority remains with the project."""
from datetime import date
import argparse
from pathlib import Path
from library import read


def evaluate(row, on):
    for key in ("rule","scope","risk","compensation","owner_role","approver_role","review_signal"):
        if not isinstance(row.get(key),str) or not row[key].strip():
            raise ValueError("Missing "+key)
    start, end = (date.fromisoformat(row[k]) for k in ("effective","expires"))
    if end <= start or not start <= on < end:
        raise ValueError("Exception outside approval window")
    if row.get("status") != "approved":
        raise ValueError("Approval absent")
    return "VALID_RECORD"


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("record",type=Path)
    p.add_argument("--on",type=date.fromisoformat,default=date.today())
    a=p.parse_args()
    print(evaluate(read(a.record),a.on))
