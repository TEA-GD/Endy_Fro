# История посещения сайтов

Модуль для согласованных корпоративных журналов. Ограничьте доступ к порталу и CSV, уведомите пользователей и определите срок хранения. Все читатели с ролью endy_reader видят записи всех ПК. Автоматической очистки нет.

## Установка на Endy

Для существующего портала с кнопкой «Активность пользователей» в управлении выполните в Bash. При установке из нового server.zip пропустите загрузку и применение патча и перейдите в каталог с browser и ingestion.

```bash
cd /opt/endy-log-browser &&
curl -fsSL https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/ExtraFeatures/updates/web-history.patch -o ~/web-history.patch &&
sudo git apply --check ~/web-history.patch &&
sudo git apply ~/web-history.patch &&
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d endy_logs < ingestion/maintenance/web-history.sql &&
sudo systemctl restart endy-log-browser
```

SQL рассчитан на локальный PostgreSQL и существующую роль endy_reader. Для другой роли исправьте две команды GRANT. Откройте «Управление» → «История посещения сайтов» или /?view=web-history. Неделя начинается с понедельника. Дата определяет весь выбранный период в UTC+3. Фильтры точные, без учёта регистра. Используйте ASCII (Punycode) для международных доменов. CSV включает все страницы.

## Импорт

Из каталога установки выполните один из вариантов. Требуется Python 3.9+. Вывод программы направляйте только в psql. Для регулярного обновления запускайте импорт по расписанию после доставки файлов. Можно повторно загрузить пересекающиеся интервалы. Совпадение всех пяти нормализованных полей считается одной записью. Время должно содержать смещение или Z.

### Корпоративный CSV в UTF-8

Подготовьте экспорт из одобренной системы. browser означает переход верхнего уровня в браузере, proxy — запрос прокси, dns — запрос DNS. Передавайте только имя домена без URL, поисковых строк и параметров. Если имя пользователя неизвестно, оставьте поле пустым. В computer можно передать IP клиента.

```csv
occurred_at,computer,account,domain,source
2026-02-01T12:10:00+03:00,PC-01,DOMAIN\ivanov,example.org,browser
2026-02-01T12:11:00+03:00,10.0.0.2,,example.org,proxy
```

```bash
set -o pipefail
python3 ingestion/import_web.py < web.csv | sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d endy_logs
```

### DNS на сервере с dnsmasq

Поддерживаются строки с датой ISO 8601 в начале и query[A] или query[AAAA] с адресом клиента. Другие строки пропускаются. При наличии журналов systemd на DNS-сервере подготовьте файл и передайте его на Endy через разрешённый канал.

```bash
sudo journalctl -u dnsmasq --since yesterday --until today -o short-iso-precise > dns.log
```

На Endy выполните

```bash
set -o pipefail
python3 ingestion/import_web.py --dnsmasq < dns.log | sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d endy_logs
```

Проверьте COPY и INSERT в выводе. COPY 0 означает отсутствие подходящих строк. DNS показывает IP источника запроса, иногда это промежуточный сервер. По этим данным нельзя установить пользователя и факт посещения. Текущий агент Endy не выгружает историю браузеров. Для точной статистики посещений нужен источник browser.

## DNS браузеров с рабочих станций Windows

Для уже установленной «Истории посещения сайтов» выполните в Bash на Endy до обновления агентов. Требуются public.agent_events и public.web_history в одной базе. Для новой установки из полного архива достаточно выполнить оба SQL-скрипта по порядку и перезапустить портал.

```bash
cd /opt/endy-log-browser &&
curl -fsSL https://raw.githubusercontent.com/TEA-GD/Endy_Fro/reorganize/endy/ExtraFeatures/updates/browser-dns.patch -o ~/browser-dns.patch &&
sudo git apply --check ~/browser-dns.patch &&
sudo git apply ~/browser-dns.patch &&
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d endy_logs < ingestion/maintenance/browser-dns.sql &&
sudo systemctl restart endy-log-browser
```

На тестовом ПК проверьте в PowerShell наличие событий DNS Sysmon. Агент сам Sysmon не устанавливает. Настройки DNS на контроллерах домена менять не нужно.

```powershell
Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Sysmon/Operational'; Id=22} -MaxEvents 1
```

Соберите обновлённый PC-Agent через Build-PC-Agent.cmd с .NET 10 SDK. В установщике отметьте Browser DNS domains and accounts (Sysmon 22), выполните Install / Update. По умолчанию сбор выключен. Уведомите пользователей и ограничьте доступ к журналам и сети передачи данных. По умолчанию TCP передаёт данные открытым текстом. При включённом архивировании исходные события также сохраняются в архиве.

Откройте несколько новых доменов. Выберите источник DNS и введите имя процесса, например firefox.exe. Данные поступают через обычный приёмник агента с записью в PostgreSQL. Проверьте результат на Endy.

```bash
sudo -u postgres psql -d endy_logs -c "SELECT occurred_at,computer,account,browser,domain FROM public.web_history WHERE browser IS NOT NULL ORDER BY occurred_at DESC LIMIT 10"
```

Учитываются chrome.exe, msedge.exe, firefox.exe, brave.exe, opera.exe, vivaldi.exe и browser.exe. Имя файла не гарантирует идентичность программы. Учётная запись берётся из поля User события. При отсутствии этого поля она остаётся пустой. Фоновые и неудачные запросы тоже учитываются. DNS через HTTPS, кэш и высокая нагрузка могут приводить к пропускам. Агент проверяет до 4096 событий за последние две минуты с интервалом не менее 30 секунд. История браузера не читается. Для прекращения сбора снимите отметку и обновите агент.
