# Runtime / Knowledge / Evolution · проверка кандидата 2026-12-07

База main: ae3591777201227d1a5ec335580423a8d42b8f66, VERSION 1.2.0. Изолированная Git-копия Fedora; Python 3.14.10 и существующий venv с jsonschema/tree-sitter. SELF_REVIEW: реализацию и проверку выполнил автор изменения.

| Проверка | Наблюдение |
|---|---|
| Реестр и трассировка | PASS: 18 методов, 99 источников, 13 навыков, 5 профилей, 24 маршрута, 54 требования |
| catalog.py --check / owner_coverage.py --check / diff --check | PASS |
| Старый route и новые opt-in маршруты | PASS; флаг experimental_outcome_quality сам по себе не активирует Runtime |
| Runtime | 23 PASS: реальный subprocess, restart, concurrent dispatch, timeout, бюджеты и usage, drift, gate, внешний эффект, interrupted reconciliation, reference snapshots |
| Knowledge и Context | 11 PASS: owner approval, scope/genre/role, blind leakage, конфликт/замена, expiry, stale evidence, actual reference export и обязательные контекстные файлы |
| Evaluation policy | 7 PASS: калибровка, критический пропуск, UNKNOWN, малая выборка, measured model routing, стоимость/caps |
| Decision engine | 4 PASS: Pareto, обязательные ограничения, гипотезы, сопоставимость и evidence |
| Evolution | 4 PASS: версия, закрытая выборка, неизвестная стоимость, critical/false-ready; REVIEW_READY не является approval |
| Runtime planner / routing | 6 PASS: L0/L3, blind roles, новое и прежнее поведение |
| Локальный сквозной пример | 1 PASS: два отдельные CLI-сессии, реальные файлы и SQLite, замороженный approved synthetic reference, проверка 2 + 3 = 5; no provider call |
| Полный unittest discover | 165 PASS, 56 новых; browser index/architecture/methods/process desktop 1280 и mobile 360 пройден |
| Независимые модельные прогоны новых навыков | NOT_RUN; 27 новых сценариев и 3 положительных контроля — fixtures |
| Реальное сравнение A/B/C, закрытый holdout, реальные предпочтения | NOT_RUN; нет доказательства прироста качества/экономии |
| Production coordinator, OS sandbox, provider caps, реальные billing receipts | NOT_RUN; локальная утилита доверяет оператору и внешней изоляции |
| Предметное тестирование людьми, Polygon/LMS импорт | NOT_RUN; новые навыки и шаблоны, не реальные учебные/контестные артефакты |

Исполняемые тесты используют локальные доверенные адаптеры и синтетические approvals, не реальные полномочия. Проверен отказ двух конкурирующих процессов от дублирования одного шага; timeout завершает локальный процесс; reconciliation сохраняет резерв. При неподтверждённом G0 следующий этап не запускается, при корректном зафиксированном G0 запускается. Внешний effect adapter не допускается вне release phase. Изменение состава/хешей принятого bundle и неподтверждённые usage receipts не дают права продолжить. Фактическая независимость, OS ACL и реальный provider billing не выводятся из заявленного principal или limits_enforced.

В сквозном примере данные синтетические, наблюдение вычислительное; private reference используется только в author packet. Фактическое usage не предоставлено, поэтому метрики стоимости/токенов остаются null, несмотря на отсутствие модельных вызовов. Ни один новый workflow не объявлен эмпирически более эффективным.

Кандидат opt-in: VERSION и автоматические пины потребителей сохранены. Независимая проверка и решение о переходе на default остаются отдельными этапами.
