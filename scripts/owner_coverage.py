"""Generate the owner's requirement coverage report from registry/requirements.json."""
import argparse
from pathlib import Path
from urllib.parse import quote

from library import ROOT, confined, index, read


REPORT = "OWNER-COVERAGE.md"


def cell(text):
    return " ".join(text.splitlines()).replace("|", r"\|")


def table(root, rows):
    lines = [
        "| Раздел и ID | Формулировка | Где смотреть | Как проверить |",
        "|---|---|---|---|",
    ]
    for row in rows:
        links = []
        for target in row["targets"]:
            path = confined(root, target)
            # The generated report can be a target of its own requirement on the first run.
            if target != REPORT and not path.exists():
                raise ValueError(f"{row['id']}: missing target {target}")
            links.append(f"[{cell(target)}]({quote(target)})")
        label = f"§{row['section']} · `{row['id']}`"
        if row["origin"] != "OWNER_REQUIREMENT":
            label += f"<br>`{row['origin']}`"
        lines.append(f"| {label} | {cell(row['statement'])} | {'<br>'.join(links)} | {cell(row['verification'])} |")
    return lines


def render(root):
    rows = index(read(root / "registry/requirements.json"))
    primary = []
    for section in range(1, 43):
        key = f"OWN-{section:03}"
        row = rows.pop(key, None)
        if not row or row["origin"] != "OWNER_REQUIREMENT" or row["section"] != section:
            raise ValueError(f"Missing or reassigned owner requirement {key}")
        primary.append(row)
    additional = sorted(rows.values(), key=lambda r: (r["section"], r["id"]))
    questions = [row for row in additional if row["origin"] == "OPEN_QUESTION"]
    clarifications = [row for row in additional if row["origin"] != "OPEN_QUESTION"]
    lines = [
        "# Покрытие требований владельца", "",
        f"Разделов поручения — {len(primary)}, дополнительных записей — {len(additional)}. "
        f"Среди дополнительных записей открытых вопросов — {len(questions)}. "
        "Формулировки, адреса и способы проверки взяты из [реестра требований](registry/requirements.json).", "",
        "Чтобы обновить отчёт, выполните `python scripts/owner_coverage.py` из корня репозитория. "
        "Чтобы проверить существование адресатов и совпадение отчёта с реестром, "
        "выполните `python scripts/owner_coverage.py --check`.", "",
        "## Исходные требования", "",
        "Все строки этого раздела имеют происхождение `OWNER_REQUIREMENT`.", "",
        *table(root, primary), "",
        "## Уточнения", "",
        *table(root, clarifications), "",
        "## Открытые вопросы", "",
        *table(root, questions), "",
        "## Ограничения проверки", "",
        "Совпадение с реестром подтверждает покрытие по адресам. "
        "Для содержательной приёмки примените способ проверки из строки и запишите "
        "версию, наблюдаемый результат и границы прогона. "
        "Результаты отдельных испытаний приведены в [протоколе](research/verification/RESULTS.md).", "",
        "Оценка затрат и качества за пределами испытанных задач требует дополнительных измерений. "
        "Область имеющихся данных описана в [отчёте об испытаниях навыков](research/verification/skill-evaluation.md). "
        "Условия расширения проверок на другие языки, платформы и продукты указаны в [открытых работах](ROADMAP.md).",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        path = confined(args.root, REPORT)
        expected = render(args.root)
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != expected:
                parser.exit(1, f"Regenerate {REPORT} with python scripts/owner_coverage.py\n")
        else:
            path.write_text(expected, encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
