# UX lifecycle — проверка кандидата

Базовый main: `95a29ac78cd18a881fb2cc11abd676abb60492f1`. Проверка изменения OWN-012-UX-LIFECYCLE в изолированном checkout на Fedora, Python 3.14.10. Режим SELF_REVIEW. Изменения не являются выпуском новой VERSION или подтверждением соблюдения инструкций агентом.

| Проверка | Наблюдаемый результат |
|---|---|
| `python3 scripts/check.py` | PASS: 18 методов, 91 источник, 9 навыков, 5 профилей, 17 маршрутов, 50 требований |
| `python3 scripts/catalog.py --check` | PASS |
| `python3 scripts/owner_coverage.py --check` | PASS |
| `git diff --check` | PASS |
| `python3 -m unittest discover -s tests -p test_ux_methodology.py -v` | 3 PASS: доступность M07 в маршрутах, стабильность основного feature route и трассировка требования |
| `python3 -m unittest discover -s tests -v` | Первый прогон: 70 тестов, FAIL из-за отсутствующих tree-sitter зависимостей в пяти тестовых методах polyglot trace (4 failures, 6 errors по subtests). Другие 65 тестовых методов без ошибок; desktop/mobile browser smoke прошёл. |
| Изолированный venv с requirements-trace.txt; `python -m unittest discover -s tests -p test_polyglot_trace.py -v` | Повтор ранее упавшей группы: 5 PASS; системные пакеты не изменялись. Полный единый повтор в venv не выполнен на момент этого отчёта. |

Новые поведенческие сценарии Codex — только fixtures, NOT_RUN; реальных пользователей не привлекали. Структурные проверки не доказывают автоматическое следование UX-методологии моделью. Исторический pin сайта и VERSION сохраняются до выпуска. Прямых изменений продукта или production не выполняли.
