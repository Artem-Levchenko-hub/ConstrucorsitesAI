# MAX Demo на Core, Commerce и Runtime

Ветка `codex/max-demo-agent`, проект Compose `yleum-max-demo`. Сайт, API, генератор, шлюз, PostgreSQL, Redis и MinIO работают на Core. Ячейки создаются штатными контроллерами Core и Commerce. Публикации используют действующий Runtime. Не разворачивайте копию планировщиков ячеек или платёжного воркера. Контроллеры сохраняют общий учёт ресурсов. У демоверсии отдельные пользователи, проекты, токены, данные и история. Реальные оплаты отключены.

Установите на Core в закрытый каталог `/opt/yleum-max-demo/vendor` только исполняемый файл из [официального OpenCode v2.5.1 (MIT)](https://github.com/anomalyco/opencode/releases/tag/v2.5.1). Для `opencode-linux-x64.tar.gz` SHA-256 равен `44fb9fb3de611c98ea42a1f5b5fc016952044f69afafd392b86f867b64291def`. Проверяйте также GitHub attestation проекта anomalyco/opencode. Скрипт проверяет SHA-256 распакованного `opencode-2.5.1`. Только generation-worker монтирует его на чтение. Модель `gpt-6.2-sol` получает шесть инструментов работы с ячейкой. Ключ LLMGW используется только шлюзом.

## Выпуск

На Core укажите полный опубликованный SHA. Для первого теста добавьте `--fixture` с локальным ответчиком `demo-fixture:8099` в закрытой сети. Для проверки конфигурации без запуска есть `--check`. Дождитесь окончания активных генераций демоверсии перед сменой образов. Запускайте во время простоя демоверсии с закрытым входом в неё. Основной сайт остаётся доступным.

~~~bash
set -euo pipefail
umask 077
cd /opt/yleum-max-demo
git -C /opt/omnia fetch -q --no-tags --no-write-fetch-head origin refs/heads/codex/max-demo-agent:refs/remotes/origin/codex/max-demo-agent
test "$sha" = "$(git -C /opt/omnia rev-parse refs/remotes/origin/codex/max-demo-agent)"
release=$PWD/releases/$sha
if [ ! -d "$release" ]; then
    mkdir -p "$PWD/releases"
    stage=$(mktemp -d "$PWD/releases/archive.XXXXXXXX")
    git -C /opt/omnia archive "$sha" | tar -xf - -C "$stage"
    mv -T "$stage" "$release"
fi
python3 "$release/infra/release/deploy-max-demo.py" "$sha"
~~~

Скрипт использует `apps/llm-gateway/deploy/full/docker-compose.yml` и `docker-compose.max-demo.yml`. Секреты отдельной установки хранятся в `private.json` с режимом 0600. Сохраните их вместе с резервной копией данных. Не печатайте отрендеренный Compose. Для наблюдения за сборкой используйте GET проекта `/generation` от его владельца. Запускайте обслуживание в отдельном одноразовом контейнере с образом той же ревизии.

Для первого выпуска создайте webroot `/opt/omnia-runtime/yleum-demo-acme` и установите только первый HTTP-блок `max-demo.nginx.conf` с временным `return 503` для / и доступом к /.well-known/acme-challenge/. Проверьте nginx и перечитайте конфигурацию. Выпустите сертификат через установленный acme.sh с этим webroot и установите пути из TLS-блока. Замените временный файл на полный `max-demo.nginx.conf` в `/etc/nginx/conf.d/yleum-max-demo.conf`. Выполните `sudo nginx -t && sudo systemctl reload nginx`. Проверьте `https://demo.fitnesss.online/api/health`, SHA, главную, вход, открытие редактора и встраивание превью. Проверьте плановое продление в `max-edge-renew.timer`.

Контроллеры Core и Commerce должны разрешать точный origin `https://demo.fitnesss.online` в `WORKSPACE_LEGACY_ORIGINS` вместе с прежними адресами. Сохраняйте `WORKSPACE_ORIGIN` и адрес API основного сайта. Не перезапускайте контроллеры при активной генерации. Сверьте frame-ancestors и работу встроенного превью. Публикация с аналитикой или интеграциями через общий relay требует маршрутизации к API владельца проекта. Проверка генерации в студии не подтверждает такую публикацию.

Для отката закройте доступ к демоверсии, дождитесь окончания её задач, запустите скрипт из сохранённого архива предыдущего SHA с сохранёнными данными и тем же именем проекта. Откатывайте код только при совместимой схеме. Не удаляйте тома и не переключайте основной чекаут.
