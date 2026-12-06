# Шаблоны Runtime / Knowledge / Evolution

Все JSON здесь — незаполненные или синтетические формы, не доверенные approvals. Сначала прочтите [протокол](../../foundations/runtime-knowledge.md). Координатор размещает control, knowledge db, закрытый holdout, expected digests и provider credentials вне авторского workspace; использует настоящую OS-изоляцию. Не хранить в публичном репозитории данные пользователей или реальные reference snapshots.

## Быстрый локальный контроль

    python examples/runtime/run.py
    python -m unittest discover -s tests -p test_runtime.py -v

Пример реально исполняет два subprocess и возобновляет состояние через CLI. Не вызывает модели. Для собственного проекта:

    python scripts/route.py visual-design --profile prototype --flag experimental_runtime

Либо добавьте experimental_runtime в flags существующего project.json. Дополнительно выберите конкретный доменный route и глубину. Флаг только возвращает маршруты/пути, не включает сервис автоматически.

## План, контекст, база опыта

- planning-request.json: явно выбранная классификация и роль-политики. `runtime_planner.py --request REQUEST --request-sha256 PIN [--registry REGISTRY --registry-sha256 PIN]` возвращает PROPOSED роли, не исполнительный план.
- runtime-manifest.json: пример структуры L1 с placeholders. Заполните абсолютные argv и зависимости с реальными хешами, идентичности, точные файлы и лимиты. Inputs source=initial имеют фиксированный sha256; source=предыдущий step требует прямой dependency и sha256=null, берётся digest записанного output. Для L2/L3 добавьте gate {plan, plan_sha256, report}; plan расположен в control, report в workspace. Имена файлов quality plan могут указывать на outputs/STEP/file.
- context-manifest.json: отдельный `context_engine.py --root ROOT --manifest MANIFEST --manifest-sha256 PIN --role ROLE --max-bytes N --output NEW_DIR`; blind packet никогда не включает oracle или author-notes. Плоские копии имеют id и расширение; для связанных файлов упакуйте проверенный архив.
- knowledge-record.json: propose (actor), approve (trusted operator; --owner для preference/requirement), retire, query или export. Поля roles обязательны, cold-reader запрещён. Evidence — относительный путь к файлу в evidence-root и хеш. Export создаёт реальные reference files и knowledge.json; его digest используется в runtime step knowledge={directory, manifest_sha256, max_bytes} (directory относительно control). Пример:

    python scripts/knowledge_store.py --db /trusted/knowledge.sqlite --evidence-root /private/references propose --record RECORD --actor AUTHOR
    python scripts/knowledge_store.py --db /trusted/knowledge.sqlite --evidence-root /private/references approve --id RECORD_ID --actor OWNER --owner
    python scripts/knowledge_store.py --db /trusted/knowledge.sqlite --evidence-root /private/references export --project PROJECT --domain design --genre pitch --topic composition --role designer --max-bytes 5000000 --output /trusted/snapshot

Сохраняйте approved positive и negative, не маскируйте предположение как предпочтение. Защищённый coordinator назначает actor; CLI не удостоверяет личность.

## Исполнение и продолжение

    python scripts/runtime.py --root WORK --control CONTROL --manifest CONTROL/manifest.json --manifest-sha256 PROTECTED_PIN status

В том же префиксе команды используйте `step`, `run --max-steps N`, `journal`. Для нужного gate добавьте к step/run `--approvals CONTROL/approvals.json --approvals-sha256 PROTECTED_APPROVAL_PIN`. Обновлять approvals можно только отдельным координатором после фактического наблюдения. При прерывании in-flight используйте `recover --step ID --operator OP --reason OBSERVATION` после остановки процесса; для retryable local без эффектов — `reconcile-local --step ID --operator OP --reason OBSERVATION --confirm-stopped-no-effects`. Для фактического биллинга `record-usage --receipt CONTROL/usage.json --receipt-sha256 PROTECTED_PIN`; usage-receipt.json — форма. Независимый источник billing и фактические ограничения провайдера обязательны. Не вычислять expected digest из изменённого автором файла непосредственно перед запуском. Без защищённого runner разрешён только локальный диагностический режим, не внешний выпуск.

## Решения, калибровка, выбор и эволюция

- decision-plan.json + decision-observations.json: `decision_engine.py --root EVIDENCE --plan PLAN --plan-sha256 PIN --observations OBS --observations-sha256 PIN`. Реальные единицы, обязательные ограничения, baseline, Pareto; гипотезы требуют эксперимента.
- calibration-cases.json, calibration-reviews.json, calibration-policy.json: закрытые размеченные положительные/отрицательные кейсы. `evaluation_policy.py calibrate --cases CASES --cases-sha256 PIN --reviews REVIEWS --reviews-sha256 PIN --policy POLICY --policy-sha256 PIN`. UNKNOWN не засчитывается как истинно отрицательный результат. Политика в шаблоне условная, не универсальная.
- model-registry.json (намеренно пуст) + model-request.json: `evaluation_policy.py route --registry REGISTRY --registry-sha256 PIN --request REQUEST --request-sha256 PIN`. Только фактические holdout наблюдения, отсутствие квалифицированной модели — блокер/решение координатора.
- evolution-proposal.json, evolution-policy.json: `evolution.py --proposal P --proposal-sha256 PIN --summary S --summary-sha256 PIN --policy POLICY --policy-sha256 PIN`, где S — защищённый результат score из evaluate_artifacts.py. REVIEW_READY не позволяет автоматически изменить методологию. Отдельная независимая рецензия и миграция.

В реальных заданиях с первым и финальным артефактом сохраняйте оба output snapshots, копируйте в соответствующие blind-ID каталоги [оценщика](../../research/verification/outcome-quality-pilot.md), переносите проверенное фактическое usage; неизвестную стоимость оставляйте null. Служебные manifests и arm не передаются reviewer. Runtime позволяет выполнять назначенные прогоны, но не является готовым интегрированным provider runner для 90 заданий: настройте защищённые адаптеры/лимиты и independently verified scoring. Платные и человеческие испытания пока NOT_RUN.
