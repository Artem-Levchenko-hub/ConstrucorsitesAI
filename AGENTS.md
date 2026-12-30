# Delivery rule (mandatory)

Every change in this repository must complete the full delivery loop:

1. Verify the change with the repository-appropriate tests, lint/type checks, and diff/data sanity checks.
2. Commit all intended changes with a clear message.
3. Push the current branch to its configured upstream (normally `origin/main`).
4. Deploy the pushed revision to the configured production server using the documented production compose/project.
5. Confirm deployment health (service status and relevant HTTP/health endpoints) and report the revision, push, deploy, and health evidence.

No silent exceptions are allowed. If verification, commit, push, credentials, SSH, deployment, or health confirmation fails, report the exact failure and do not claim completion. Do not leave a change described as complete while it remains undeployed; future work must resume the delivery loop before starting unrelated changes.

Use only the documented production deployment path. Do not deploy the development `infra/` stack in place of production. Preserve unrelated working-tree changes and never force-push or rewrite history.

## Полосы прокрутки Yleum

Новые страницы, панели, списки и диалоги используют общие стили из `apps/web/src/app/globals.css`.
Оставляйте нативную прокрутку. Вертикальный ползунок тонкий, малозаметный и скруглённый. Он находится внутри блока, отступает от углов окна и становится заметнее при наведении. У него нет отдельного фона, белой линии и стрелок.
Для мыши используйте ползунок шириной 4 px в зоне захвата 12 px. Цвет в покое `rgb(119 134 164 / 32%)`, отступ от торцов диалога 18 px. Для браузеров с системными полосами выбирайте тонкий вариант с прозрачной дорожкой.
Не задавайте собственные цвета, толщину или оформление ползунка в компонентах. Не допускайте горизонтальных полос и боковой прокрутки страницы. Сохраняйте доступ к содержимому лент и таблиц с помощью свайпа и клавиатуры. Не обрезайте содержимое.
Проверяйте длинный контент в коротком окне, доступ к последнему элементу с клавиатуры, перетаскивание мышью и свайп на телефоне. На сенсорных устройствах без мыши и в режиме высокой контрастности сохраняйте системное оформление.

## Observe a production generation

Use the project owner's editor or `GET /api/projects/{project_id}/generation` and match the returned run ID. For server-side Python diagnostics, use the [Core maintenance launcher](infra/release/generation-drain.md#observe-one-generation). Running Python with `docker exec` inside the serving API or workers can interrupt an active generation, even for a read-only query.

## Refactor touched code as part of every change (mandatory)

- Whenever changing a function, review and refactor that function and the directly related surrounding code in the same change. Remove relevant duplication, simplify control flow, clarify names and responsibilities, and reuse existing helpers where this improves the work. Do not postpone necessary local cleanup to an unspecified future task.
- Keep the refactoring focused on the behavior being changed and its immediate collaborators. Preserve existing behavior outside the requested change, public contracts, ownership and security checks, data, and side effects. Review nearby code even when it needs no change; do not manufacture cosmetic edits in already clear code.
- Verify the changed behavior and the behavior affected by the refactoring with appropriate existing checks; add regression coverage where a meaningful risk is not covered. Report the local cleanup and verification alongside the functional change.
- If cleanup requires a cross-subsystem redesign or unrelated migration, record it as a separate scoped task instead of expanding the current change silently. This rule does not authorize extra paid model calls or concurrent edits to the same files.

## MAX versioning and restoration work

- For live rollback/readiness work, identify the local, pushed, and live revisions where applicable and reproduce the smallest safe failing user flow before a detailed plan or implementation. Use an isolated test app and existing version pairs where possible; protect customer data and avoid extra AI generations or paid canaries without a concrete evidence gap. If live testing is unavailable, record the exact blocker and continue safe independent checks.
- For full restoration acceptance, close these cases one at a time: (1) a version with no business data restores and runs; (2) compatible business data survives an exact, AI-free restore; (3) incompatible data produces `needs_changes` and is adapted only after the explicit “Адаптировать и восстановить” action and normal generation admission. For each case record expected/actual behavior, revision and environment, relevant UI/API/log evidence, data persistence, and the next falsifying check.
- Keep one short checkpoint with accepted results, current blocker, changed files, and next action. Search the affected modules first; show bounded excerpts while preserving complete relevant logs. Reuse evidence and passed checks until a code or environment change could invalidate them.
- Delegate only independent, bounded work that improves completion time or assurance. Give each agent a specific question, file ownership when editing, and a stop condition; keep Git and deployment serial. Avoid repeated agent polling and status messages without new evidence. Retain independent review, live acceptance tests, and the full delivery rule above.
- Judge an optimization by accepted live scenarios, elapsed time, rework, and model calls together. Keep it only when correctness and coverage hold and the completed result becomes cheaper or faster; lower token counts alone are not success.
