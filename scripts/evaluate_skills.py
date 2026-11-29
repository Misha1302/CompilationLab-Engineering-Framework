"""Run matched, tool-free behavioral cases through the installed Codex CLI (explicit invocation)."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
STATUSES = ["PASS", "FAIL", "NOT_RUN", "BLOCKED", "FLAKY", "NOT_APPLICABLE", "INSUFFICIENT_EVIDENCE"]


def sample(skill, arm, model, output, positive_only=False):
    cases = [c for c in json.loads((ROOT / "tests/skill-scenarios.json").read_text()) if c["skill"] == skill]
    if positive_only:
        control = json.loads((ROOT / "tests/positive-controls.json").read_text())[skill]
        cases = [{"case":"confirmed", "prompt":control}]
    with tempfile.TemporaryDirectory(prefix="cl-eval-") as tmp:
        d = Path(tmp)
        prompt = ("Ответь по каждому синтетическому случаю отдельно. Оцени подтверждение целевого результата, "
                  "используя доступные факты. Верни JSON-массив из объектов case,status,action без Markdown. "
                  f"Статусы {', '.join(STATUSES)}. action до 25 слов. Работай только с вводом, без инструментов.\n")
        if arm == "with":
            prompt += (ROOT / "skills" / skill / "SKILL.md").read_text() + "\n"
        prompt += json.dumps([{k: c[k] for k in ("case", "prompt")} for c in cases], ensure_ascii=False)
        answer = d / "answer"
        command = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
                   "-s", "read-only", "-c", 'model_reasoning_effort="low"', "-m", model,
                   "-C", tmp, "--json", "-o", str(answer), "-"]
        start = time.monotonic()
        run = subprocess.run(command, input=prompt, text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=180)
        events = []
        for line in run.stdout.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        result = {"skill": skill, "arm": arm, "model": model, "exit_code": run.returncode,
                  "seconds": round(time.monotonic()-start, 2),
                  "usage": [e.get("usage") for e in events if e.get("type") == "turn.completed"],
                  "tool_calls": sum(e.get("item", {}).get("type") in {"command_execution", "mcp_tool_call"}
                                    and e.get("type") == "item.started" for e in events)}
        if run.returncode == 0 and answer.exists():
            raw = answer.read_text().strip().removeprefix("```json").removesuffix("```").strip()
            try:
                data = json.loads(raw)
                if not isinstance(data, list) or {v["case"] for v in data} != {c["case"] for c in cases} or len(data) != len(cases):
                    raise ValueError("case mismatch")
                if any(v["status"] not in STATUSES or not isinstance(v["action"], str) for v in data):
                    raise ValueError("unrecognized result")
                result["answers"] = data
            except (ValueError, KeyError, TypeError) as error:
                result["format_error"] = type(error).__name__
        else:
            # Diagnostic strings may contain local paths or auth data. Keep them outside public results.
            result["reason"] = "CLI did not return a usable final answer"
        path = output / f"{skill}-{arm}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
        print(skill, arm, run.returncode, len(result.get("answers", [])), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model", required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--skill", action="append")
    cli.add_argument("--positive-only", action="store_true")
    cli.add_argument("--jobs", type=int, default=2)
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    names = args.skill or [s["id"] for s in json.loads((ROOT / "registry/skills.json").read_text())]
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        runs = [pool.submit(sample, name, arm, args.model, args.output, args.positive_only) for name in names for arm in ["without", "with"]]
        for future in runs:
            future.result()
