# MAX Demo на одном сервере

Ветка `codex/max-demo-agent`, полный production Compose с проектом `yleum-max-demo`. На одном Linux-хосте работают сайт, API, очередь генераций, шлюз, PostgreSQL, Redis, MinIO, контроллер Project Cells, машины приложений и nginx. Публикации используют локальный Docker. У демоверсии отдельные пользователи, проекты, ключи и данные. Оплата баланса отключена.

Установите на сервере в закрытый каталог `/opt/yleum-max-demo/vendor` только исполняемый файл из [официального OpenCode v2.5.1 (MIT)](https://github.com/anomalyco/opencode/releases/tag/v2.5.1). Для `opencode-linux-x64.tar.gz` SHA-256 равен `44fb9fb3de611c98ea42a1f5b5fc016952044f69afafd392b86f867b64291def`. Проверяйте также GitHub attestation проекта anomalyco/opencode. Скрипт проверяет SHA-256 распакованного `opencode-2.5.1`. Только generation-worker монтирует его на чтение. Модель `gpt-6.2-sol` получает шесть инструментов работы с ячейкой. Ключ LLMGW используется только шлюзом.

## Подготовка

- Создайте каталог `/opt/yleum-max-demo` с правами 0700 для отдельной учётной записи с доступом к Docker, штатному запуску systemd и проверке и перезагрузке nginx. Установите Docker Compose с поддержкой `!override`, Python 3.11+, uv в `~/.local/bin` и Python 3.14 для контроллера. Используйте только один контроллер ячеек на этом сервере.
- Сохраните `controller.key` из 32 случайных байтов в hex и `server-settings.json` с правами 0600. В объекте `platform` нужны строковые значения переменных из `environment()`, включая LLMGW, юридическую информацию и проверку входа, бюджеты выдачи и хранилища. В объекте `images` укажите семь закреплённых идентификаторов образов из `max-demo-controller.py`. Проверьте их локальное наличие и совместимость протоколов с шаблонами. Не переносите базу, внутренние ключи и платежи другого сайта.
- Зарезервируйте сети `172.31.208.0/24` и `10.214.0.0/16` и порты 3107, 8207, 9017 и 6200–6399. Для внутреннего API разрешите только TCP 8013 от первой сети через интерфейс `br-yleum-demo` на 172.31.208.1. Внешний доступ нужен к 80 и 443. Контроллер слушает только адрес моста. Зарезервируйте каталог кэша `/var/cache/yleum-npm-tarballs` для служебной учётной записи.
- Настройте DNS `demo.fitnesss.online` и `*.preview.demo.fitnesss.online` на один сервер. Для начальной проверки ACME используйте HTTP-блок `max-demo.nginx.conf` с временным ответом 503 на главной и webroot `/var/www/yleum-demo-acme`. Выпустите сертификаты Certbot с именами `demo.fitnesss.online` и `preview.demo.fitnesss.online`. Второй покрывает `*.preview.demo.fitnesss.online` и требует подтверждения DNS-01. При ручном управлении DNS обновляйте TXT при каждом продлении. Настройте deploy hook проверки и перезагрузки nginx.
- Установите `infra/security/nginx/platform-header-values.conf` в `/etc/nginx/conf.d/yleum-platform-header-values.conf` и `platform-https-headers.conf` из того же каталога в `/etc/nginx/snippets/yleum-platform-https-headers.conf`. Убедитесь в отсутствии конфликтов имён nginx.

## Отказы модели

Для запроса OpenCode к Sol действуют четыре попытки в пределах исходного срока. После подтверждённого временного отказа LLMGW (500, 502, 503, 504) или ошибки соединения до отправки запроса паузы составляют 2, 6 и 18 секунд. Более долгий `Retry-After` имеет приоритет. При неопределённом исходе сверяется сохранённый ответ. Уже выполненные команды ячейки повторно не запускаются.

Чтобы включить резерв, в закрытом `server-settings.json` задайте в `platform` строки `AITUNNEL_TEXT_FALLBACK_ENABLED=true` и `AITUNNEL_TEXT_API_KEY`. При необходимости укажите `AITUNNEL_TEXT_ORGANIZATION_ID`. Только gateway получает текстовый ключ. После двух подтверждённых отказов на одном запросе доступна попытка через AI Tunnel с той же моделью и инструментами. Новый шаг снова начинает LLMGW. Без резервного ключа оставьте флаг выключенным. Для отключения резерва выключите флаг и перевыпустите демо после завершения активных сборок.

## Выпуск

Сверьте полный SHA с опубликованной веткой и передайте по SSH результат `git archive --format=tar.gz "$sha" apps/api apps/web apps/orchestrator apps/llm-gateway infra/release infra/security` в пустой каталог `/opt/yleum-max-demo/releases/$sha`. Проверяйте архив до запуска. Дождитесь завершения активных генераций и публикаций, временно закройте доступ к демо. На сервере выполните из каталога релиза следующие команды.

~~~bash
set -euo pipefail
umask 077
release=/opt/yleum-max-demo/releases/$sha
cd "$release"
python3 infra/release/deploy-max-demo.py "$sha" --check
python3 infra/release/deploy-max-demo.py "$sha"
apps/orchestrator/.venv/bin/python -m yleum_orchestrator.services.machine_npm_seed --repo "$release"
sudo install -m 644 infra/release/max-demo.nginx.conf /etc/nginx/conf.d/yleum-max-demo.conf
sudo nginx -t && sudo systemctl reload nginx
~~~

Скрипт объединяет `apps/llm-gateway/deploy/full/docker-compose.yml` и `docker-compose.max-demo.yml`. Установка создаёт `private.json` 0600, квоту закрытого бакета ответов модели, `media-map.conf`, отдельный сервис `yleum-demo-orchestrator.service` и каталог динамических vhost. Сохраните секреты вместе с резервной копией данных. Не выводите отрендеренный Compose. Запуск `--reuse-api-from <полный SHA>` допустим для проверенного локального образа предыдущего релиза, только если оба контекста сборки API совпадают с архивом нового релиза. Проверьте идентификатор образа при переносе.

Для прогона без списания добавьте `--fixture` при закрытом доступе и запустите локальный HTTP-сервис `demo-fixture:8099` в сети `yleum-max-demo_yleum-prod` с GET /health и POST /v1/chat/completions. Тестовый шлюз получает фиктивный ключ. После теста заново запустите выпуск без `--fixture` и уберите ответчик. Оплачиваемую генерацию выполняйте только с разрешения владельца.

Проверьте `https://demo.fitnesss.online/api/health`, одинаковый SHA API, обоих воркеров, web и контроллера, ответ БД шлюза. Проверьте вход, редактор, рабочие кнопки приложения и встраивание превью с точным origin студии в frame-ancestors. Следите за ID запуска через GET проекта `/generation` от владельца. Используйте отдельный одноразовый контейнер для обслуживания. Сборка в студии сама по себе не подтверждает публикацию в MAX.

Для отката закройте вход в демоверсию, дождитесь завершения задач и повторите выпуск из сохранённого архива предыдущего совместимого SHA с теми же секретами и данными. Сохраните тома и восстановите конфигурацию nginx предыдущего релиза.
