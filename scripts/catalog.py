"""Render the human catalog and its dependency graph from canonical registries."""
import argparse
from pathlib import Path
from library import ROOT, records


def render(root):
    methods = sorted(records(root,"methods-*.json"), key=lambda r:r["id"])
    lines = ["# Каталог", "", "Выберите сценарий в разделе маршрутов. Для просмотра одной задачи используйте `scripts/route.py`.", "",
             "## Методологии", "", "| ID | Метод | Учитываемые практики |", "|---|---|---|"]
    for r in methods:
        lines.append(f"| {r['id']} | [{r['title']}]({r['path']}) | {', '.join(r['practices'])} |")
    lines += ["","## Зависимости","","Стрелка указывает от предпосылки к зависимому модулю.","","```mermaid","flowchart LR"]
    for r in methods:
        lines.append("  "+r["id"])
        for dep in r["dependencies"]:
            lines.append(f"  {dep} --> {r['id']}")
    lines += ["```","","## Навыки","","| Навык | Тип | Методы |","|---|---|---|"]
    for r in records(root,"skills.json"):
        lines.append(f"| [{r['id']}]({r['path']}) | {r['type']} | {', '.join(r['methods'])} |")
    lines += ["","## Профили","","Условные методы включаются флагом. Полный набор категорий задан в [реестре](registry/profiles.json).","",
              "| Профиль | Когда использовать | Обязательные | Условия |","|---|---|---|---|"]
    for r in records(root,"profiles.json"):
        cond=', '.join(f"{k} при {v}" for k,v in r['conditional'].items())
        lines.append(f"| {r['id']} | {r['purpose']} | {', '.join(r['must'])} | {cond} |")
    lines += ["","## Маршруты","","| Playbook | Запуск | Решение | Ожидаемый артефакт |","|---|---|---|---|"]
    for r in records(root,"playbooks.json"):
        lines.append(f"| `{r['id']}` · {r['title']} | {r['trigger']} | {r['decision']} | {r['output']} |")
    lines += ["","## Источники","","| ID | Первоисточник | Проверенное утверждение | Ограничение |","|---|---|---|---|"]
    for r in sorted(records(root,"sources-*.json"), key=lambda r:r["id"]):
        def esc(s):return str(s).replace("|","\\|").replace("\n"," ")
        lines.append(f"| {r['id']} | [{esc(r['title'])}]({r['url']}) · {r['accessed']} | {esc(r['claim'])} | {esc(r['limits'])} |")
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    path=ROOT/"CATALOG.md"
    content=render(ROOT)
    if args.check:
        if not path.exists() or path.read_text()!=content:
            p.exit(1,"Catalog needs regeneration\n")
    else:
        path.write_text(content)
