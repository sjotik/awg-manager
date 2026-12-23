"""Russian and English messages. Language: --lang, then the lang setting, then the system locale."""

import os

RU = {
    "warn": "Внимание: {}",
    "error": "Ошибка: {}",
    "need_root": "запустите от root",
    "locked": "менеджер уже выполняется в другом окне",
    "not_configured": "сервер не настроен, сначала выполните: {} setup",
    "already_configured": "сервер {} уже настроен; переустановка: {} setup --force",
    "iface_busy": "интерфейс {} уже существует или включена служба {}; чтобы взять её под управление: {} import",
    "file_broken": "файл {} повреждён",
    "conf_unreadable": "конфиг {} не читается, изменения не применены",
    "conf_empty": "конфиг {} пустой, изменения не применены",
    "iface_down": "интерфейс {} не запущен: изменения применятся при старте службы",
    "bad_args": "неверные аргументы: {}",
    "unknown_cmd": "неизвестная команда: {} (см. --help)",
    "json_menu": "меню недоступно с --json",
    "cmd_failed": "команда {} завершилась с ошибкой: {}",
    "os_error": "{}",
    "postinst_found": "Найдены данные в {}: служба {} и сбор трафика включены.",
    # setup
    "install_hint": "Ответ 0 на любой вопрос — выход без изменений.",
    "q_lang": "Language / Язык: 1. English  2. Русский  (0 — exit / выход)",
    "bad_lang": "1 = English, 2 = Русский",
    "reinstall_warning": ("Переустановка создаст новые ключи сервера: все выданные клиентам конфиги перестанут "
                          "работать."),
    "q_reinstall": "Переустановить?",
    "cancelled": "Отменено.",
    "q_subnet": "VPN подсеть",
    "bad_subnet": "Неверная подсеть {}. Пример: 10.66.66.0/24 (префикс от /16 до /28).",
    "q_port": "UDP-порт",
    "port_busy": "Порт {} уже занят другой программой.",
    "bad_port": "Неверный порт {}. Введите число от 1 до 65535.",
    "q_wan": "Внешний интерфейс для NAT (есть: {})",
    "no_iface": "Интерфейс {} не найден.",
    "q_endpoint": "Адрес сервера для клиентов (IP или домен)",
    "bad_endpoint": "Неверный адрес сервера [{}]: нужен IPv4 или доменное имя.",
    "q_dns": "DNS для клиентов (можно несколько через запятую)",
    "bad_dns": "Неверный DNS: нужны IPv4-адреса, например 1.1.1.1, 8.8.8.8.",
    "q_qr": "Показывать QR-код при добавлении клиента? (будет установлен qrencode)",
    "q_engine": "Ваш выбор",
    "bad_engine": "Выберите 1, 2 или 3 (1 — только если модуль ядра доступен).",
    "installing_qrencode": "Установка qrencode...",
    "building_go": "Сборка amneziawg-go ({}), это займёт несколько минут...",
    "temp_swap": "Памяти меньше 1 ГБ: временно включаю swap на 1 ГБ для сборки",
    "swap_failed": "не удалось включить swap, сборке может не хватить памяти",
    "removing_build_pkgs": "Удаление пакетов для сборки: {}",
    "build_failed": "сборка не удалась, используется готовая сборка из пакета",
    "backup_saved": "Резервная копия: {}",
    "ufw_missing": "ufw не установлен, правила фаервола не добавлялись",
    "ufw_added": "ufw: открыт {}/udp, разрешён выход клиентов через {}",
    "ufw_inactive": "ufw установлен, но выключен: правила добавлены и заработают при включении",
    "started": "{} запущен: {}:{}/udp, подсеть {}, сервер {}",
    "service_failed": "служба {} не запустилась, смотрите: journalctl -u {} -n 50",
    "setup_next": "Добавить клиента: {} add ИМЯ",
    "restore_bad_value": "архив {}: недопустимое значение ({}), ничего не изменено",
    "restore_too_big": "архив {}: распакованные файлы больше {} МБ, ничего не изменено",
    "restore_hooks": ("архив {}: в конфиге сервера чужие команды, они выполнились бы от root:\n  {}\nНичего не "
                      "изменено. Если это ваш архив и команды ваши: restore ФАЙЛ --trust"),
    "restore_hooks_trusted": "восстанавливаются чужие команды конфига сервера (--trust):\n  {}",
    # web panel
    "q_web_intro": "Веб-панель управления:",
    "web_opt_off": "выключена (включить позже: {0} web local | {0} web public)",
    "web_opt_local": "только с этого сервера, 127.0.0.1 — вход через SSH-туннель (рекомендуется)",
    "web_opt_public": "из интернета — только по HTTPS и по секретному адресу",
    "q_web_mode": "Выбор",
    "q_web_port": "TCP-порт панели",
    "web_bad_port": "порт {} занят или неверный ({}–{})",
    "q_web_user": "Логин панели",
    "q_web_password": "Пароль панели (не меньше {} символов, пусто — придумать): ",
    "q_web_password2": "Ещё раз: ",
    "web_weak_password": "пароль — от {} до {} символов",
    "web_first_login": "  логин и пароль задаются при первом входе: откройте адрес выше",
    "web_login_reset": "Логин и пароль сброшены: при следующем открытии панель попросит задать новые.",
    "web_password_mismatch": "пароли не совпадают",
    "web_bad_user": "логин «{}»: 3–32 символа, латиница, цифры, . _ -",
    "web_login_set": "Логин панели: {}",
    "web_password_generated": "Пароль панели: {}  — сохраните, больше он не показывается",
    "web_sessions_dropped": "Все входы в панель завершены: войдите заново.",
    "installing_pkg": "Установка {}...",
    "web_cert_found": "Найдены сертификаты certbot — какой использовать для панели:",
    "web_cert_self": "самоподписанный (браузер покажет предупреждение; сверьте отпечаток)",
    "q_web_cert": "Сертификат",
    "web_cert_pair": "нужны оба ключа: --cert ФАЙЛ --key ФАЙЛ",
    "web_bad_cert": "сертификат {} не подходит: {}",
    "web_bad_allow": "не IP-адрес и не подсеть: {} (пример: 192.0.2.10 или 198.51.100.0/24)",
    "web_allow_many": "слишком много адресов в списке: не больше {}",
    "web_allow_list": "Панель открывается только с: {} (и всегда с 127.0.0.1 — для SSH-туннеля).",
    "web_allow_any": "Панель открывается с любых адресов.",
    "web_bad_trial": "--trial: от {1} до {2} секунд, получено {0}",
    "web_confirmed": "Новые настройки доступа к панели подтверждены.",
    "web_no_trial": "Нечего подтверждать: пробной смены нет.",
    "web_rolled_back": "Новые настройки панели не подтверждены вовремя — возвращены прежние.",
    "update_never": "Обновления ещё не проверялись: {} update check",
    "update_latest": "Установлена последняя версия: {}.",
    "update_available": "Доступна версия {} (установлена {}). Что нового: {}\nУстановить: {} update install",
    "update_installing": "Идёт установка обновления: journalctl -u {}",
    "update_last_failed": "Обновление до {} не установилось, журнал: {}",
    "update_done": "Обновление до {} установлено (журнал: {}).",
    "update_started": "Установка {} запущена отдельной службой. Ход: journalctl -fu {}",
    "update_check_failed": "не удалось узнать о новой версии на GitHub: {}",
    "update_download_failed": "не удалось скачать обновление: {}",
    "update_too_big": "файл обновления слишком большой: {}",
    "update_not_newer": "обновлять нечего: установлена {}, последняя {}",
    "update_unsigned": "релиз {} не подписан — установка отменена",
    "update_bad_signature": "подпись релиза {} не прошла проверку ключом из пакета — установка отменена",
    "update_bad_sum": "контрольная сумма {} не совпадает с подписанной — установка отменена",
    "update_no_asset": "в релизе {} нет пакета {}",
    "update_no_key": "в этой сборке нет ключа проверки релизов — обновите пакет вручную",
    "update_no_gpgv": "нечем проверить подпись (нет ни gpgv, ни sqv): apt install gpgv",
    "update_busy": "обновление уже устанавливается: journalctl -u {}",
    "update_start_failed": "не удалось запустить установку: {}",
    "release_not_found": "в релизах проекта нет версии {}",
    "install_deps_failed": "apt не может поставить зависимости: {}",
    "no_space": "мало места в {}: нужно около {} МБ, свободно {} МБ",
    "svc_not_configured": "не настроен",
    "svc_not_installed": "не установлен",
    "svc_installed": "{} уже установлен",
    "svc_configured": "{} уже настроен",
    "svc_not_installed_err": "{} не установлен: сначала awg-manager-panel install",
    "svc_install_started": "{} {}: подпись и суммы проверены, места хватает — установка идёт (journalctl -u {})",
    "svc_remove_started": "{}: удаление идёт отдельной службой (journalctl -u {})",
    "svc_removed": "{} удалён вместе с настройками и клиентами (журнал: {})",
    "svc_remove_failed": "{}: удалить не удалось, журнал: {}",
    "no_service": "сервис не выбран или не установлен",
    "panel_installing": ("Веб-панель — отдельный пакет awg-manager-panel: скачиваю {} из релизов проекта, проверяю "
                         "подпись…"),
    "panel_install_failed": "пакет панели не установился, журнал: {}",
    "panel_not_installed": ("Веб-панель не установлена. Включить (пакет панели поставится сам): {0} web local | {0} "
                            "web public"),
    "panel_not_installed_err": "веб-панель не установлена: {} web local | web public",
    "panel_already": "Веб-панель уже включена и управляет этим сервисом: {}",
    "panel_install_later": "Панель не установлена: {}. VPN настроен; поставить панель позже: {} web local",
    "panel_enable_failed": ("Панель не включилась: {}. Включить вручную: awg-manager-panel local | awg-manager-panel "
                            "public"),
    "panel_help": """{prog} — веб-панель для awg-manager и wg-manager (одна на сервер)

  {prog}                         состояние панели и сервисов
  {prog} local [--port N]        включить: только с сервера (SSH-туннель)
  {prog} public [--port N] [--host ИМЯ] [--cert F --key F]   включить из интернета (HTTPS)
  {prog} off                     выключить
  {prog} login [--user ИМЯ]      задать логин и пароль (--reset — задать при первом входе)
  {prog} path                    новый секретный путь
  {prog} allow [add|remove|set АДРЕС…|clear]   доступ только с этих адресов
  {prog} renew                   перевыпустить свой сертификат
  {prog} services                установленные сервисы
  {prog} install awg|wg          поставить сервис из релиза (подпись, место на диске)
  {prog} remove awg|wg           удалить сервис полностью: настройки, клиенты, ключи (резервную копию — заранее)
  {prog} setup awg|wg [--subnet --port --iface --endpoint --dns]   первичная настройка сервиса
  {prog} update [check|install]  обновить панель и сервисы

  --json  ответ в JSON     --lang ru|en  язык     -y  без вопросов""",
    "web_off": "Веб-панель выключена.",
    "web_not_set": "веб-панель ещё не настраивалась: {} web local | web public",
    "web_status_off": ("Веб-панель выключена. Включить: {0} web local (через SSH-туннель) или {0} web public (из "
                       "интернета, HTTPS)"),
    "web_status": "Веб-панель: {}\n  адрес: {}\n  служба: {}",
    "web_user": "  логин: {}",
    "web_mode_local": "только с этого сервера (127.0.0.1)",
    "web_mode_public": "из интернета (HTTPS)",
    "web_tunnel": ("  вход с вашего компьютера: ssh -L {}:127.0.0.1:{} root@СЕРВЕР, затем в браузере "
                   "http://127.0.0.1:{}/{}/"),
    "web_fingerprint": "  отпечаток сертификата (SHA-256), сверьте в браузере при первом входе:\n  {}",
    "web_hosts": "  панель отвечает на имена: {} (добавить: {} web public --host ИМЯ)",
    "running": "работает",
    "stopped": "остановлена",
    "setup_hint": "Настройте сервер: {} setup",
    # clients
    "q_nick": "Имя клиента (латиница, цифры, . _ -; Enter — назад, 0 — выход)",
    "bad_nick": "Недопустимое имя [{}]: только латиница, цифры, точка, дефис, подчёркивание, до 32 символов.",
    "nick_taken": "Имя {} уже занято.",
    "bad_ip": "Адрес {} не подходит: нужен свободный IPv4 из подсети {}.",
    "no_free_ip": "в подсети {} не осталось свободных адресов",
    "client_added": "Клиент {} добавлен: {}",
    "client_conf": "Конфиг: {}",
    "q_client_number": "Номер клиента",
    "no_clients": "Клиентов нет.",
    "client_not_found": "клиент {} не найден",
    "client_conf_missing": "конфиг клиента {} не найден",
    "no_private_key": ("у клиента {} нет приватного ключа (подхвачен из старой установки): выпустите новый конфиг "
                       "командой {} reissue {}"),
    "client_removed": "Клиент {} удалён.",
    "q_confirm_remove": "Удалить клиента {}?",
    "uninstall_not_pkg": "{} не установлен как пакет: удалять нечего",
    "q_keep_data": "Сохранить конфиги, ключи и историю трафика в {}? (их подхватит повторная установка пакета)",
    "q_confirm_uninstall": "Удалить пакет {}? VPN остановится, данные останутся.",
    "q_confirm_purge": ("Удалить пакет {} ВМЕСТЕ С ДАННЫМИ? Ключи сервера и всех клиентов будут удалены (копия — в "
                        "/root)."),
    "uninstalling": "Удаление пакета {}...",
    "uninstalling_purge": "Удаление пакета {} вместе с данными...",
    "uninstall_dpkg_busy": "менеджер пакетов занят другой установкой, повторите позже: {}",
    "uninstall_failed": "удаление не удалось: {}",
    "uninstalled": "Пакет {} удалён. Данные остались в {}.",
    "uninstalled_purge": "Пакет {} удалён вместе с данными; копия сохранена в /root.",
    "import_other_manager": "конфигом управляет другая программа ({}): остановите её, иначе изменения будут затираться",
    "import_none": "в {} нет конфигов для подхвата",
    "import_many": "найдено несколько конфигов ({}): укажите нужный через --conf",
    "import_bad_conf": "{}: нет PrivateKey, ListenPort или IPv4 в Address (для AmneziaWG — ещё параметров обфускации)",
    "import_found": "Найдено пиров: {} в {}. Дайте им имена (Enter — предложенное).",
    "import_peer": "  ключ {}  адреса {}  подключение {}  трафик {}",
    "q_import_name": "Имя",
    "import_saveconfig": "в конфиге было SaveConfig = true: убрано, иначе служба затирала бы изменения менеджера",
    "import_failed_rollback": "своя служба не запустилась — возвращаю штатную",
    "import_done": "Подхвачено пиров: {} из {}. Работает служба {}; исходный конфиг не тронут.",
    "import_endpoint": "Адрес сервера для новых клиентов: {} (изменить: {} config set endpoint АДРЕС)",
    "import_no_keys": ("У подхваченных клиентов нет приватных ключей: конфиг и QR им не показать; при потере конфига "
                       "— {} reissue ИМЯ"),
    "import_no_rollback": "подхвата не было: откатывать нечего",
    "import_rolled_back": "Откат выполнен: снова работает {} с {}.",
    "q_confirm_reissue": "Выпустить новые ключи клиенту {}? Его старый конфиг перестанет работать.",
    "list_nav": "b. Назад    0. Выход",
    "list_server": "Сервер: {}:{}/udp, подсеть {}",
    "list_header": ["ИМЯ", "IP", "ПОДКЛЮЧЕНИЕ", "ОТ КЛИЕНТА", "К КЛИЕНТУ", "СОЗДАН", "ИСТОЧНИК"],
    "src_created": "создан", "src_imported": "подхвачен",
    "never": "никогда",
    "ago_s": "{} с назад", "ago_m": "{} мин назад", "ago_h": "{} ч назад", "ago_d": "{} дн назад",
    # service
    "restarting": "Перезапуск {} (все клиенты переподключатся)...",
    "restarted": "{} перезапущен.",
    "restart_failed": "служба не запустилась",
    # menu
    "menu_title": "Выберите действие:",
    "menu_items": [
        "1. Установка и настройка {}",
        "2. Добавить клиента",
        "3. Удалить клиента",
        "4. Список клиентов",
        "5. Показать конфиг и QR клиента",
        "6. Перезапуск службы {}",
        "0. Выход",
    ],
    "q_choice": "Ваш выбор",
    "bad_choice": "Неверный выбор.",
    "press_enter": "Enter — продолжить, 0 — выход: ",
    "yes_no": "Y/n", "no_yes": "y/N",
    # traffic
    "no_peers": "Нет пиров",
    "new_peer": "Новый пир {}...: RX={}, TX={}",
    "processed": "Обработано пиров: {}",
    "skipped_interval": "Рано: прошлый снимок {} назад, период {}. Пропуск (--force — снять сейчас).",
    "db_error": "база {} недоступна ({}), замер пропущен",
    "bad_month": "неверный формат месяца. Используйте ГГГГ-ММ, например {}",
    "stats_title": "Отчёт по трафику {} за {}",
    "empty_db": "База пустая: сборщик трафика ещё не запускался",
    "no_data": "Нет данных за указанный период",
    "stats_header": ["КЛИЕНТ", "СКАЧАЛ", "ОТДАЛ", "ВСЕГО"],
    "total": "ИТОГО",
    "removed_mark": "{} (удалён)",
    "note_dir": "Скачал — трафик от сервера к клиенту (tx сервера), отдал — от клиента к серверу (rx сервера).",
    "note_units": "Единицы двоичные: 1 MiB = 1 048 576 байт, 1 GiB = 1 073 741 824 байт, 1 TiB = 1024 GiB.",
    "help": """Использование: {prog} [КОМАНДА] [аргументы] [ключи]
Без команды — интерактивное меню.

  import [--conf ФАЙЛ] [--names ФАЙЛ] | --rollback
                         взять под управление существующую установку
  setup                  установка и настройка сервера
                         [--subnet СЕТЬ] [--port N] [--iface ИНТЕРФЕЙС] [--endpoint АДРЕС]
                         [--dns DNS] [--qr yes|no] [--keepalive N] [--lang ru|en] [--force]{engine}
  add ИМЯ                добавить клиента [--ip IP] [--dns DNS] [--keepalive N]{add_route}
  remove ИМЯ             удалить клиента
  list                   список клиентов
  show ИМЯ               конфиг и QR клиента [--conf|--qr]
  stats [ГГГГ-ММ]        отчёт по трафику за месяц [--name ИМЯ]
  collect                снимок трафика [--force]
  rename СТАРОЕ НОВОЕ    переименовать клиента
  reissue ИМЯ            новые ключи клиенту (старый конфиг перестаёт работать)
  status                 состояние службы, правил, сбора трафика{engine_cmd}{outbound}
  config list|get КЛЮЧ|set КЛЮЧ ЗНАЧЕНИЕ   настройки
  backup [ФАЙЛ]          резервная копия
  restore ФАЙЛ [--trust] восстановление из копии (--trust — разрешить свои команды PostUp в конфиге)
  web [off|local|public|login|path]   веб-панель: состояние, выключить, только 127.0.0.1 (SSH-туннель),
                         из интернета (HTTPS) [--port N] [--cert Ф --key Ф] [--host ИМЯ];
                         логин и пароль; новый адрес
  web allow [add|remove|set IP…|clear]   с каких адресов открывается панель (пусто — с любых)
  update [check|install] новая версия из релизов проекта: проверить, установить (подпись проверяется)
  restart | start | stop служба (restart и stop разрывают подключения)
  uninstall [--keep-data|--purge]   удалить пакет (без ключа спросит про данные)

Ключи: --json  --lang ru|en  -y/--yes  -h/--help  --version
  --check                проверить команду (аргументы и правила nft), ничего не меняя
Коды возврата: 0 успех, 1 ошибка, 2 неверные аргументы, 3 сервер не настроен""",
    "help_outbound": """
  outbound [list]        outbound'ы каскада: исходящие туннели к выходным серверам
  outbound add ИМЯ --conf ФАЙЛ   добавить outbound по клиентскому конфигу wg/awg выходного сервера
  outbound remove ИМЯ    удалить outbound
  outbound rename ИМЯ НОВОЕ   переименовать outbound (клиенты остаются за ним, туннель не перезапускается)
  outbound geo ИМЯ КОД   задать страну outbound'а вручную (DE, NL…); auto — определять автоматически""",
    "ob_added": "Outbound {} добавлен: {}, {}, интерфейс {}.",
    "ob_removed": "Outbound {} удалён.",
    "ob_exists": "outbound {} уже есть",
    "ob_not_found": "outbound {} не найден",
    "ob_none": "Outbound'ов нет. Добавить: {} outbound add ИМЯ --conf ФАЙЛ",
    "ob_too_many": "outbound'ов уже {}: больше нельзя",
    "ob_bad_conf": "неверный конфиг outbound'а: {}",
    "ob_bad_value": "неверный конфиг outbound'а: {} = {}",
    "ob_need_sections": "нужны ровно одна секция [Interface] и одна [Peer]",
    "ob_no_key": "нет {}",
    "ob_no_ipv4": "в Address нет IPv4-адреса",
    "ob_dropped": "из конфига не взяты: {} (каскад сам задаёт маршруты, команды из конфига не выполняются)",
    "help_cascade": """
  cascade [on|off [--to direct|OUTBOUND]]
                         каскад: клиенты выходят в интернет только через outbound'ы; при выключении
                         клиентам с маршрутом cascade нужно новое место (--to, в терминале — вопрос)""",
    "st_cascade": "Каскад",
    "cascade_off": "выключен",
    "cascade_on_v": "включён, outbound'ов {}, поднято {}",
    "cascade_no_rules": "правила не стоят, клиенты могут выходить напрямую (вернуть: {} cascade on)",
    "cascade_rule_failed": "не удалось поставить ip rule каскада: {}",
    "cascade_blocks_vpn": "{}; VPN не запущен, чтобы клиенты не вышли напрямую (выключить каскад: {} cascade off)",
    "cascade_no_outbounds": "нет outbound'ов: сначала добавьте хотя бы один ({} outbound add ИМЯ --conf ФАЙЛ)",
    "cascade_nft_failed": "не удалось поставить правила каскада: {}",
    "cascade_turned_on": "Каскад включён: клиенты выходят в интернет только через outbound'ы.",
    "cascade_turned_off": "Каскад выключен: клиенты выходят в интернет напрямую.",
    "cascade_some_down": "outbound'ов не поднято: {}; их соединения блокируются (состояние: {} outbound list)",
    "ob_last_cascade": ("{0} — последний outbound, а каскад включён: без outbound'ов клиенты каскада остались бы без "
                        "интернета. Сначала выключите каскад: {1} cascade off (спросит, куда перевести клиентов)"),
    "help_balancer": """
  balancer [ping|random|roundrobin|load]   режим выбора outbound'а для новых соединений""",
    "cfg_probe_targets": ("адреса проб outbound'ов каскада (1–4 IPv4 или имени хоста через запятую, не адреса этого "
                          "сервера)"),
    "bal_mode_ping": "по пингу (самый быстрый)",
    "bal_mode_random": "случайный",
    "bal_mode_roundrobin": "по кругу",
    "bal_mode_load": "по нагрузке (меньше трафика — больше новых соединений)",
    "ob_share": "доля {} %",
    "bal_show": "Балансер: {}; наблюдатель {}; пробы: {}",
    "bal_observer_on": "работает",
    "bal_observer_off": "не запущен",
    "bal_set": "Режим балансера: {}.",
    "bal_healed": "правила каскада пропали — возвращены",
    "bal_alive": "{}: снова жив",
    "bal_targets": "адреса проб изменились: {} — проверяю outbound'ы заново",
    "bal_dead": "{}: мёртв, новые соединения — через другие outbound'ы",
    "bal_restart": "{}: давно мёртв — перезапуск его службы",
    "ob_alive": "жив",
    "ob_alive_ms": "жив, {} мс",
    "ob_dead": "мёртв",
    "cascade_alive_v": "живых {}",
    "cascade_no_observer": "наблюдатель не работает",
    "cascade_probing": "идёт первая проверка",
    "cascade_selected_v": "выбран {}",
    "ob_selected": "выбран",
    "bal_selected": "самый быстрый: {} ({} мс)",
    "bal_switched": "самый быстрый теперь {} ({} мс), был {} ({} мс)",
    "cascade_mode_v": "балансер: {}",
    "ob_q_remove": "Удалить outbound {}?",
    "ob_line": "строка {}",
    "ob_addr_conflict": "адрес туннеля {} занят: {}",
    "ob_addr_clients": "подсеть клиентов сервера",
    "ob_addr_local": "адрес этого сервера",
    "ob_conf_unreadable": "файл {} не читается: {}",
    "ob_not_regular": "это не обычный файл",
    "ob_too_big": "больше {} КБ",
    "ob_start_failed": "outbound {} добавлен, но туннель не запустился, смотрите: journalctl -u {} -n 50",
    "ob_still_up": "интерфейс {} не остановился, снимите его вручную: ip link del {}",
    "ob_kind_awg": "AmneziaWG",
    "ob_kind_wg": "WireGuard",
    "ob_down": "не запущен",
    "ob_renamed": "Outbound {} переименован в {} (интерфейс {} тот же, туннель не перезапускался).",
    "ob_renamed_clients": "Закреплённые клиенты ({}) остались за ним: {}",
    "ob_rename_same": "новое имя совпадает со старым: {}",
    "ob_geo_bad": "страна задаётся двухбуквенным кодом (DE, NL, FI) или auto: {}",
    "ob_geo_set": "{}: страна {} (задана вручную)",
    "ob_geo_auto": "{}: страна снова определяется автоматически (сервисы сейчас не ответили — повтор позже)",
    "ob_geo_found": "{}: страна {} (определена по IP сервера)",
    "ob_header": ["ИМЯ", "СТРАНА", "ИНТЕРФЕЙС", "ПРОТОКОЛ", "СЕРВЕР", "СОСТОЯНИЕ", "ПОДКЛЮЧЕНИЕ", "ПРИНЯТО",
                  "ОТПРАВЛЕНО", "ДОБАВЛЕН"],
    # client route
    "help_route": """
  route [ИМЯ]            маршрут клиентов: настроенный и что действует сейчас
  route ИМЯ [ИМЯ ...] cascade|direct|OUTBOUND [--fallback blocked|cascade|direct]
                         сменить маршрут (несколько клиентов — всё или ничего); резерв — что делать,
                         когда outbound клиента мёртв (по умолчанию blocked)
  route ИМЯ [ИМЯ ...] --fallback blocked|cascade|direct   сменить только резерв""",
    "help_add_route": ("\n                         [--route cascade|direct|OUTBOUND] [--fallback "
                       "blocked|cascade|direct]"),
    "route_header": ["КЛИЕНТ", "МАРШРУТ", "ПРИ ОТКАЗЕ", "СЕЙЧАС"],
    "list_route": "МАРШРУТ",
    "route_mode_cascade": "каскад",
    "route_mode_direct": "напрямую",
    "route_mode_direct_long": "напрямую (с адреса этого сервера)",
    "route_mode_outbound": "outbound {}",
    "route_fb_blocked": "заблокировать",
    "route_fb_cascade": "каскад",
    "route_fb_direct": "напрямую",
    "route_now_blocked": "заблокирован",
    "route_reason_cascade_off": "каскад выключен",
    "route_reason_all_dead": "все outbound'ы мертвы",
    "route_reason_outbound_dead": "резерв: {} мёртв",
    "route_reason_outbound_missing": "резерв: {} нет",
    "route_set": "Маршрут {}: {}.",
    "route_set_fb": "Маршрут {}: {}, при отказе — {}.",
    "route_now": "{}: сейчас {}",
    "client_route": "Маршрут: {}",
    "route_direct_warn": ("{} выходит в интернет с адреса этого сервера, мимо каскада (NAT в интернет — правила "
                          "сервера)"),
    "route_fallback_direct_warn": "при отказе {1} клиент {0} выйдет в интернет с адреса этого сервера",
    "route_saved_inactive": ("{}: каскад выключен, маршрут cascade действует, когда каскад включён; пока клиент "
                             "выходит напрямую"),
    "route_cascade_off_note": "Каскад выключен: маршрут cascade действует, когда каскад включён (пока — напрямую).",
    "route_client_ambiguous": ("«{0}» — и клиент, и маршрут: непонятно, менять резерв или назначать маршрут. Для "
                               "смены только резерва не указывайте его последним"),
    "route_ambiguous": ("«{0}» — и маршрут, и имя outbound'а из прежней версии, выбрать одно из двух молча нельзя. "
                        "Пересоздайте outbound {0} под другим именем (команды — в outbound list) и повторите"),
    "route_bad_value": "{} не годится как маршрут: cascade, direct или имя outbound'а",
    "route_ob_not_found": "outbound {} не найден (есть: {})",
    "route_fallback_needs_outbound": "резерв (--fallback) задаётся только клиенту, закреплённому за outbound'ом: {}",
    "route_no_ipv4": "у клиента {} нет IPv4-адреса: его маршрут не действует",
    "route_overlap": ("адреса клиента {} пересекаются с адресами другого клиента с особым маршрутом: его маршрут не "
                      "действует"),
    "route_plan_failed": "маршруты клиентов не прочитаны ({}): все клиенты — в общем потоке каскада",
    "ob_name_reserved": "имя {} занято: cascade, direct и blocked — маршруты клиентов. Выберите другое",
    "ob_pinned": "за outbound'ом {} закреплены клиенты: {}. Сначала смените их маршрут, например: {} route {} cascade",
    "ob_pinned_n": "клиентов: {}",
    "ob_reserved_legacy": ("outbound {0} назван так же, как маршрут клиента: закрепить за ним клиента нельзя. "
                           "Пересоздайте его под другим именем: cp {1} /root/ob.conf; {2} outbound remove {0}; {2} "
                           "outbound add НОВОЕ_ИМЯ --conf /root/ob.conf"),
    "cascade_off_pinned_v": ("выключен (балансер не работает), закреплённых за outbound'ами клиентов {} — для них "
                             "правила стоят"),
    "cascade_no_rules_pinned": "правила не стоят, закреплённые клиенты могут выходить напрямую",
    "cascade_routes_v": "клиенты: напрямую {}, через свой outbound {}",
    "cascade_routes_blocked_v": "заблокировано {}",
    "cascade_routes_fb_v": "на резерве {}",
    "cascade_turned_on_direct": ("клиентов с маршрутом direct: {}, они выходят напрямую, мимо каскада (сменить: {} "
                                 "route ИМЯ cascade)"),
    "cascade_turned_off_pinned": ("Каскад выключен: балансер не работает; закреплённые за outbound'ами клиенты ({}) "
                                  "выходят через свои outbound'ы, остальные — напрямую."),
    "cascade_off_need_to": ("у клиентов ({}) маршрут cascade: укажите, куда их направить — {} cascade off --to "
                            "direct|OUTBOUND (маршрут сменится насовсем)"),
    "cascade_off_q_to": "Клиентов с маршрутом cascade: {}. Куда их направить? Маршрут сменится насовсем.",
    "cascade_off_moved": "Маршрут клиентов ({}) сменён на «{}».",
    "q_number": "Номер",
    # --check
    "check_ok": "Проверка пройдена: {}; ничего не изменено.",
    "check_nft_ok": "правила nft проверены (nft -c)",
    "check_nft_none": "таблица каскада не нужна",
    "check_nft_skipped": "правила nft не затрагиваются",
    "check_nft_failed": "правила nft не прошли проверку: {}",
    "check_unsupported": "--check не поддерживается для «{}» (поддерживают: {})",
    "help_engine": "\n                         [--engine kernel|userspace|build]",
    "config_header": ["КЛЮЧ", "ЗНАЧЕНИЕ", "ОПИСАНИЕ"],
    "cfg_lang": "язык: ru или en",
    "cfg_qr": "QR в add и show: yes или no",
    "cfg_default_dns": "DNS для новых клиентов",
    "cfg_keepalive": "PersistentKeepalive новых клиентов, секунды",
    "cfg_endpoint": "адрес сервера в конфигах новых клиентов",
    "cfg_collect_interval": "период снимка трафика: 30m, 1h, 12h, 1d (не меньше 5m)",
    "cfg_history_days": "хранить историю трафика, дней (0 — всю)",
    "config_unknown_key": "неизвестная настройка {}; есть: {}",
    "config_bad_value": "неверное значение {} = {}: {}",
    "config_set": "{} = {}",
    "client_renamed": "Клиент {} переименован в {}.",
    "client_reissued": "Клиенту {} выпущены новые ключи: старый конфиг больше не работает.",
    "restore_no_file": "файл {} не найден",
    "restore_bad_archive": "{} не похож на резервную копию менеджера",
    "restored": "Восстановлено из {}: клиентов {}.",
    "st_yes": "да", "st_no": "нет",
    "st_package": "Пакет", "st_service": "Служба", "st_server": "Сервер", "st_clients": "Клиенты",
    "st_clients_v": "{} (на связи последние 3 минуты: {})",
    "st_forward": "Пересылка пакетов",
    "st_forward_override": "{} выключает её при загрузке",
    "st_ufw_none": "не установлен", "st_ufw_on": "включён", "st_ufw_off": "выключен",
    "st_port_rule": "правило порта", "st_fwd_rule": "правило пересылки",
    "st_collect": "Сбор трафика",
    "st_collect_v": "каждые {}, последний снимок {}, следующая проверка {}",
    "st_engine": "Движок",
    "q_engine_intro": "Как запускать AmneziaWG:",
    "engine_opt_kernel": ("модуль ядра — быстрее всего (сборка на сервере через DKMS: ~700 МБ на диске, несколько "
                          "минут)"),
    "engine_opt_userspace": "amneziawg-go из пакета (userspace) — без сборки",
    "engine_opt_build": "свежая сборка amneziawg-go на сервере (нужно ~300 МБ памяти и несколько минут)",
    "engine_unavailable": "недоступно:",
    "kmod_checking": "Проверяю, можно ли собрать модуль ядра...",
    "engine_kernel": "модуль ядра",
    "engine_userspace": "userspace (amneziawg-go из пакета)",
    "engine_build": "userspace (своя сборка amneziawg-go)",
    "kmod_arch": "архитектура {} не поддерживается",
    "kmod_container": "сервер — контейнер ({}): загружать модули ядра в нём нельзя",
    "kmod_modules_disabled": "загрузка модулей ядра запрещена (kernel.modules_disabled = 1)",
    "kmod_secure_boot": "включена Secure Boot: ядро не загрузит неподписанный модуль",
    "kmod_reboot_first": ("ядро обновлено, но сервер не перезагружен (работает {}, установлено {}): перезагрузите "
                          "сервер и повторите"),
    "kmod_no_headers": "в репозиториях нет заголовков для ядра {} (пакет {})",
    "kmod_disk": "мало места на диске: свободно {} МБ, нужно {} МБ",
    "kmod_no_source": "в пакете нет исходников модуля ({})",
    "kmod_unsupported": "модуль ядра на этом сервере не собрать:\n{}",
    "kmod_pkgs_note": "Будут установлены пакеты для сборки (останутся для пересборки после обновлений ядра): {}",
    "kmod_installing_pkgs": "Установка пакетов: {}",
    "kmod_pkgs_failed": "не удалось установить пакеты для сборки:\n{}",
    "kmod_building": "Сборка модуля ядра amneziawg {} для ядра {} (несколько минут)...",
    "kmod_build_failed": "модуль ядра не собрался:\n{}\nПолный журнал: {}",
    "kmod_load_failed": "модуль собран, но не загрузился:\n{}",
    "kmod_removed": "Модуль ядра удалён.",
    "kmod_left_pkgs": ("Пакеты для сборки (dkms, заголовки ядра, компилятор) оставлены: ими может пользоваться что-то "
                       "ещё. Убрать: apt purge dkms && apt autoremove"),
    "kmod_foreign": "Модуль amneziawg уже установлен другим пакетом ({}): используется он, свой не собираю.",
    "kmod_setup_failed": "модуль ядра не используется, работает amneziawg-go. Причина: {}",
    "kmod_upgraded": "Собрана новая версия модуля ядра ({}); она заработает после «{} restart» или перезагрузки.",
    "kmod_postinst_failed": "модуль ядра не собран: VPN работает на amneziawg-go. Вернуть модуль: {} engine kernel",
    "q_engine_switch": "Переключить на «{}»? VPN перезапустится, подключения прервутся на несколько секунд.",
    "engine_build_failed": "свежая сборка amneziawg-go не удалась, движок не изменён",
    "engine_switched": "Готово: работает {}.",
    "engine_kernel_not_running": ("модуль собран, но интерфейс поднят не на нём: смотрите «journalctl -u "
                                  "awg-manager@*» и «dkms status»"),
    "engine_foreign_kernel": ("в системе есть модуль ядра из другого пакета ({}): awg-quick всегда выбирает модуль "
                              "ядра, если он есть"),
    "st_kernel": "ядро {}",
    "st_kmod_not_built": "для ядра {} модуль не собран",
    "st_kmod_not_loaded": "модуль не загружен",
    "st_kmod_fallback": "выбран модуль ядра, но {} — работает amneziawg-go. Пересобрать: awg-manager engine kernel",
    "help_engine_cmd": "\n  engine [kernel|userspace|build]   как запускать AmneziaWG: модуль ядра или userspace",
    "kmod_upgrade_failed": "новая версия модуля ядра ({}) не собралась, работает прежняя ({}). Журнал сборки: {}",
    "st_firewall": "Фаервол",
    "st_fw_none": "ufw и firewalld нет",
    "st_fw_not_managed": "правила не трогаю (подхваченная установка)",
    "st_fw_blocked": "⚠ ручные правила не пропускают VPN — см. ниже",
    "fw_no_manager": "ufw и firewalld не найдены: правила фаервола не добавлялись",
    "firewalld_added": "firewalld: открыт {}/udp, интерфейс {} в зоне trusted (пересылка разрешена)",
    "fw_blocks_input": "фаервол {} ({}) отбрасывает входящие пакеты VPN: порт не разрешён",
    "fw_blocks_forward": "фаервол {} ({}) запрещает пересылку: клиенты не выйдут в интернет",
    "fw_hint_file": "  Добавьте в цепочку {} таблицы {} в файле правил (обычно /etc/nftables.conf):",
    "fw_hint_now": "  и примените файл (nft -f /etc/nftables.conf) или добавьте сразу, до перезагрузки правил:",
    "fw_hint_cmds": "  Выполните:",
    "fw_hint_save": "  и сохраните правила, чтобы они пережили перезагрузку (например, netfilter-persistent save).",
}

EN = {
    "warn": "Warning: {}",
    "error": "Error: {}",
    "need_root": "run as root",
    "locked": "the manager is already running in another session",
    "not_configured": "the server is not configured, run first: {} setup",
    "already_configured": "the {} server is already configured; to reinstall: {} setup --force",
    "iface_busy": "interface {} already exists or service {} is enabled; to take it over: {} import",
    "file_broken": "file {} is corrupted",
    "conf_unreadable": "config {} cannot be parsed, changes not applied",
    "conf_empty": "config {} is empty, changes not applied",
    "iface_down": "interface {} is down: changes will apply when the service starts",
    "bad_args": "invalid arguments: {}",
    "unknown_cmd": "unknown command: {} (see --help)",
    "json_menu": "the menu is not available with --json",
    "cmd_failed": "command {} failed: {}",
    "os_error": "{}",
    "postinst_found": "Found data in {}: the {} service and traffic collection are enabled.",
    "install_hint": "Answer 0 to any question to exit without changes.",
    "q_lang": "Language / Язык: 1. English  2. Русский  (0 — exit / выход)",
    "bad_lang": "1 = English, 2 = Русский",
    "reinstall_warning": "Reinstalling creates new server keys: all client configs issued so far will stop working.",
    "q_reinstall": "Reinstall?",
    "cancelled": "Cancelled.",
    "q_subnet": "VPN subnet",
    "bad_subnet": "Invalid subnet {}. Example: 10.66.66.0/24 (prefix from /16 to /28).",
    "q_port": "UDP port",
    "port_busy": "Port {} is already used by another program.",
    "bad_port": "Invalid port {}. Enter a number from 1 to 65535.",
    "q_wan": "External interface for NAT (available: {})",
    "no_iface": "Interface {} not found.",
    "q_endpoint": "Server address for clients (IP or domain)",
    "bad_endpoint": "Invalid server address [{}]: an IPv4 address or a domain name is required.",
    "q_dns": "DNS for clients (several allowed, comma-separated)",
    "bad_dns": "Invalid DNS: IPv4 addresses are required, e.g. 1.1.1.1, 8.8.8.8.",
    "q_qr": "Show a QR code when adding a client? (qrencode will be installed)",
    "q_engine": "Your choice",
    "bad_engine": "Choose 1, 2 or 3 (1 only if the kernel module is available).",
    "installing_qrencode": "Installing qrencode...",
    "building_go": "Building amneziawg-go ({}), this takes a few minutes...",
    "temp_swap": "Less than 1 GB of RAM: enabling a temporary 1 GB swap for the build",
    "swap_failed": "could not enable swap, the build may run out of memory",
    "removing_build_pkgs": "Removing build packages: {}",
    "build_failed": "the build failed, using the prebuilt binary from the package",
    "backup_saved": "Backup: {}",
    "ufw_missing": "ufw is not installed, no firewall rules were added",
    "ufw_added": "ufw: opened {}/udp, allowed client traffic out via {}",
    "ufw_inactive": "ufw is installed but disabled: the rules were added and will apply once it is enabled",
    "started": "{} is running: {}:{}/udp, subnet {}, server {}",
    "service_failed": "service {} failed to start, see: journalctl -u {} -n 50",
    "setup_next": "Add a client: {} add NAME",
    "restore_bad_value": "archive {}: invalid value ({}), nothing changed",
    "restore_too_big": "archive {}: unpacked files exceed {} MB, nothing changed",
    "restore_hooks": ("archive {}: the server config contains foreign commands that would run as root:\n  {}\nNothing "
                      "changed. If this is your archive and these are your commands: restore FILE --trust"),
    "restore_hooks_trusted": "restoring foreign server config commands (--trust):\n  {}",
    # web panel
    "q_web_intro": "Web control panel:",
    "web_opt_off": "off (enable later: {0} web local | {0} web public)",
    "web_opt_local": "from this server only, 127.0.0.1 — open it through an SSH tunnel (recommended)",
    "web_opt_public": "from the internet — HTTPS only, at a secret address",
    "q_web_mode": "Choice",
    "q_web_port": "Panel TCP port",
    "web_bad_port": "port {} is busy or invalid ({}–{})",
    "q_web_user": "Panel login",
    "q_web_password": "Panel password (at least {} characters, empty — generate): ",
    "q_web_password2": "Again: ",
    "web_weak_password": "the password must be {} to {} characters",
    "web_first_login": "  the login and password are set on the first visit: open the address above",
    "web_login_reset": "Login and password cleared: the panel will ask for new ones when opened next.",
    "web_password_mismatch": "passwords do not match",
    "web_bad_user": "login \"{}\": 3–32 characters, Latin letters, digits, . _ -",
    "web_login_set": "Panel login: {}",
    "web_password_generated": "Panel password: {}  — save it, it is not shown again",
    "web_sessions_dropped": "All panel sessions have ended: sign in again.",
    "installing_pkg": "Installing {}...",
    "web_cert_found": "certbot certificates found — which one should the panel use:",
    "web_cert_self": "self-signed (the browser will warn; compare the fingerprint)",
    "q_web_cert": "Certificate",
    "web_cert_pair": "both are needed: --cert FILE --key FILE",
    "web_bad_cert": "certificate {} cannot be used: {}",
    "web_bad_allow": "not an IP address or subnet: {} (e.g. 192.0.2.10 or 198.51.100.0/24)",
    "web_allow_many": "too many addresses in the list: at most {}",
    "web_allow_list": "The panel opens only from: {} (and always from 127.0.0.1, for an SSH tunnel).",
    "web_allow_any": "The panel opens from any address.",
    "web_bad_trial": "--trial: {1} to {2} seconds, got {0}",
    "web_confirmed": "The new panel access settings are confirmed.",
    "web_no_trial": "Nothing to confirm: no trial change is pending.",
    "web_rolled_back": "The new panel settings were not confirmed in time; the previous ones are back.",
    "update_never": "Updates have not been checked yet: {} update check",
    "update_latest": "The latest version is installed: {}.",
    "update_available": "Version {} is available ({} installed). What's new: {}\nInstall: {} update install",
    "update_installing": "An update is being installed: journalctl -u {}",
    "update_last_failed": "The update to {} failed, log: {}",
    "update_done": "The update to {} is installed (log: {}).",
    "update_started": "Installing {} in a separate service. Progress: journalctl -fu {}",
    "update_check_failed": "could not get the latest version from GitHub: {}",
    "update_download_failed": "could not download the update: {}",
    "update_too_big": "update file too large: {}",
    "update_not_newer": "nothing to update: {} installed, latest {}",
    "update_unsigned": "release {} is not signed; installation cancelled",
    "update_bad_signature": ("the signature of release {} does not verify with the key in the package; installation "
                             "cancelled"),
    "update_bad_sum": "the checksum of {} does not match the signed one; installation cancelled",
    "update_no_asset": "release {} has no package {}",
    "update_no_key": "this build has no release verification key; update the package manually",
    "update_no_gpgv": "nothing to verify the signature with (neither gpgv nor sqv): apt install gpgv",
    "update_busy": "an update is already being installed: journalctl -u {}",
    "update_start_failed": "could not start the installation: {}",
    "release_not_found": "the project releases have no version {}",
    "install_deps_failed": "apt cannot install the dependencies: {}",
    "no_space": "not enough space in {}: about {} MB needed, {} MB free",
    "svc_not_configured": "not set up",
    "svc_not_installed": "not installed",
    "svc_installed": "{} is already installed",
    "svc_configured": "{} is already set up",
    "svc_not_installed_err": "{} is not installed: awg-manager-panel install first",
    "svc_install_started": "{} {}: signature and checksums verified, enough space — installing (journalctl -u {})",
    "svc_remove_started": "{}: removal is running in a separate service (journalctl -u {})",
    "svc_removed": "{} removed together with its settings and clients (log: {})",
    "svc_remove_failed": "{}: removal failed, log: {}",
    "no_service": "no service selected or it is not installed",
    "panel_installing": ("The web panel is a separate package, awg-manager-panel: downloading {} from the project "
                         "releases, checking the signature…"),
    "panel_install_failed": "the panel package did not install, log: {}",
    "panel_not_installed": ("The web panel is not installed. Enable it (the panel package installs itself): {0} web "
                            "local | {0} web public"),
    "panel_not_installed_err": "the web panel is not installed: {} web local | web public",
    "panel_already": "The web panel is already on and manages this service: {}",
    "panel_install_later": "The panel was not installed: {}. The VPN is set up; install the panel later: {} web local",
    "panel_enable_failed": ("The panel did not start: {}. Enable it by hand: awg-manager-panel local | "
                            "awg-manager-panel public"),
    "panel_help": """{prog} — web panel for awg-manager and wg-manager (one per server)

  {prog}                         panel and services state
  {prog} local [--port N]        enable: from the server only (SSH tunnel)
  {prog} public [--port N] [--host NAME] [--cert F --key F]   enable from the internet (HTTPS)
  {prog} off                     disable
  {prog} login [--user NAME]     set the login and password (--reset — set on the first visit)
  {prog} path                    new secret path
  {prog} allow [add|remove|set ADDRESS…|clear]   access only from these addresses
  {prog} renew                   reissue the own certificate
  {prog} services                installed services
  {prog} install awg|wg          install a service from the release (signature, disk space)
  {prog} remove awg|wg           remove a service completely: settings, clients, keys (take a backup first)
  {prog} setup awg|wg [--subnet --port --iface --endpoint --dns]   first-time setup of a service
  {prog} update [check|install]  update the panel and the services

  --json  JSON output     --lang ru|en  language     -y  no questions""",
    "web_off": "The web panel is off.",
    "web_not_set": "the web panel has not been set up yet: {} web local | web public",
    "web_status_off": ("The web panel is off. Enable: {0} web local (through an SSH tunnel) or {0} web public (from "
                       "the internet, HTTPS)"),
    "web_status": "Web panel: {}\n  address: {}\n  service: {}",
    "web_user": "  login: {}",
    "web_mode_local": "from this server only (127.0.0.1)",
    "web_mode_public": "from the internet (HTTPS)",
    "web_tunnel": ("  from your computer: ssh -L {}:127.0.0.1:{} root@SERVER, then open http://127.0.0.1:{}/{}/ in "
                   "the browser"),
    "web_fingerprint": "  certificate fingerprint (SHA-256), compare it in the browser on the first visit:\n  {}",
    "web_hosts": "  the panel answers to: {} (add one: {} web public --host NAME)",
    "running": "running",
    "stopped": "stopped",
    "setup_hint": "Configure the server: {} setup",
    "q_nick": "Client name (Latin letters, digits, . _ -; Enter to go back, 0 to exit)",
    "bad_nick": "Invalid name [{}]: Latin letters, digits, dot, hyphen and underscore only, up to 32 characters.",
    "nick_taken": "Name {} is already taken.",
    "bad_ip": "Address {} is not usable: a free IPv4 address from subnet {} is required.",
    "no_free_ip": "no free addresses left in subnet {}",
    "client_added": "Client {} added: {}",
    "client_conf": "Config: {}",
    "q_client_number": "Client number",
    "no_clients": "No clients.",
    "client_not_found": "client {} not found",
    "client_conf_missing": "config of client {} not found",
    "no_private_key": ("client {} has no private key (taken over from a previous installation): issue a new config "
                       "with {} reissue {}"),
    "client_removed": "Client {} removed.",
    "q_confirm_remove": "Remove client {}?",
    "uninstall_not_pkg": "{} is not installed as a package: nothing to remove",
    "q_keep_data": "Keep configs, keys and traffic history in {}? (a reinstall of the package picks them up)",
    "q_confirm_uninstall": "Remove package {}? The VPN stops, the data stays.",
    "q_confirm_purge": ("Remove package {} TOGETHER WITH ITS DATA? Server and client keys will be deleted (a copy "
                        "goes to /root)."),
    "uninstalling": "Removing package {}...",
    "uninstalling_purge": "Removing package {} with its data...",
    "uninstall_dpkg_busy": "the package manager is busy with another installation, try again later: {}",
    "uninstall_failed": "removal failed: {}",
    "uninstalled": "Package {} removed. The data is kept in {}.",
    "uninstalled_purge": "Package {} removed with its data; a copy was saved to /root.",
    "import_other_manager": ("the config is managed by another program ({}): stop it first, otherwise changes will be "
                             "overwritten"),
    "import_none": "no configs to take over in {}",
    "import_many": "several configs found ({}): choose one with --conf",
    "import_bad_conf": "{}: no PrivateKey, ListenPort or IPv4 Address (for AmneziaWG also the obfuscation parameters)",
    "import_found": "Found {} peers in {}. Name them (Enter keeps the suggestion).",
    "import_peer": "  key {}  addresses {}  last handshake {}  traffic {}",
    "q_import_name": "Name",
    "import_saveconfig": ("the config had SaveConfig = true: removed, otherwise the service would overwrite the "
                          "manager's changes"),
    "import_failed_rollback": "the manager's service failed to start, restoring the original one",
    "import_done": "Took over {} peers from {}. Service {} is running; the original config is untouched.",
    "import_endpoint": "Server address for new clients: {} (change: {} config set endpoint ADDRESS)",
    "import_no_keys": ("Taken-over clients have no private keys: their config and QR cannot be shown; if a config is "
                       "lost — {} reissue NAME"),
    "import_no_rollback": "nothing was taken over: nothing to roll back",
    "import_rolled_back": "Rolled back: {} is running again with {}.",
    "q_confirm_reissue": "Issue new keys for client {}? Their old config will stop working.",
    "list_nav": "b. Back    0. Exit",
    "list_server": "Server: {}:{}/udp, subnet {}",
    "list_header": ["NAME", "IP", "LAST HANDSHAKE", "FROM CLIENT", "TO CLIENT", "CREATED", "SOURCE"],
    "src_created": "created", "src_imported": "imported",
    "never": "never",
    "ago_s": "{}s ago", "ago_m": "{} min ago", "ago_h": "{}h ago", "ago_d": "{}d ago",
    "restarting": "Restarting {} (all clients will reconnect)...",
    "restarted": "{} restarted.",
    "restart_failed": "the service failed to start",
    "menu_title": "Choose an action:",
    "menu_items": [
        "1. Install and configure {}",
        "2. Add a client",
        "3. Remove a client",
        "4. List clients",
        "5. Show a client's config and QR code",
        "6. Restart the {} service",
        "0. Exit",
    ],
    "q_choice": "Your choice",
    "bad_choice": "Invalid choice.",
    "press_enter": "Enter to continue, 0 to exit: ",
    "yes_no": "Y/n", "no_yes": "y/N",
    "no_peers": "No peers",
    "new_peer": "New peer {}...: RX={}, TX={}",
    "processed": "Peers processed: {}",
    "skipped_interval": "Too early: last snapshot {} ago, interval {}. Skipped (use --force to take one now).",
    "db_error": "database {} is unavailable ({}), snapshot skipped",
    "bad_month": "invalid month format. Use YYYY-MM, e.g. {}",
    "stats_title": "{} traffic report for {}",
    "empty_db": "Database is empty: the traffic collector has not run yet",
    "no_data": "No data for this period",
    "stats_header": ["CLIENT", "DOWNLOADED", "UPLOADED", "TOTAL"],
    "total": "TOTAL",
    "removed_mark": "{} (removed)",
    "note_dir": ("Downloaded: traffic from the server to the client (server tx). Uploaded: from the client to the "
                 "server (server rx)."),
    "note_units": "Binary units: 1 MiB = 1,048,576 bytes, 1 GiB = 1,073,741,824 bytes, 1 TiB = 1024 GiB.",
    "help": """Usage: {prog} [COMMAND] [arguments] [options]
Without a command: interactive menu.

  import [--conf FILE] [--names FILE] | --rollback
                         take over an existing installation
  setup                  install and configure the server
                         [--subnet NET] [--port N] [--iface IFACE] [--endpoint ADDR]
                         [--dns DNS] [--qr yes|no] [--keepalive N] [--lang ru|en] [--force]{engine}
  add NAME               add a client [--ip IP] [--dns DNS] [--keepalive N]{add_route}
  remove NAME            remove a client
  list                   list clients
  show NAME              a client's config and QR code [--conf|--qr]
  stats [YYYY-MM]        monthly traffic report [--name NAME]
  collect                take a traffic snapshot [--force]
  rename OLD NEW         rename a client
  reissue NAME           new keys for a client (the old config stops working)
  status                 service, rules and traffic collection state{engine_cmd}{outbound}
  config list|get KEY|set KEY VALUE   settings
  backup [FILE]          create a backup
  restore FILE [--trust] restore from a backup (--trust — allow your own PostUp commands in the config)
  web [off|local|public|login|path]   web panel: status, turn off, 127.0.0.1 only (SSH tunnel),
                         from the internet (HTTPS) [--port N] [--cert F --key F] [--host NAME];
                         login and password; new address
  web allow [add|remove|set IP…|clear]   which addresses may open the panel (empty: any)
  update [check|install] new version from the project releases: check, install (signature verified)
  restart | start | stop service (restart and stop drop connections)
  uninstall [--keep-data|--purge]   remove the package (asks about the data without a flag)

Options: --json  --lang ru|en  -y/--yes  -h/--help  --version
  --check                check a command (arguments and nft rules) without changing anything
Exit codes: 0 success, 1 error, 2 invalid arguments, 3 server not configured""",
    "help_outbound": """
  outbound [list]        cascade outbounds: outgoing tunnels to exit servers
  outbound add NAME --conf FILE   add an outbound from the exit server's wg/awg client config
  outbound remove NAME   remove an outbound
  outbound rename NAME NEW   rename an outbound (pinned clients stay, the tunnel is not restarted)
  outbound geo NAME CC   set the outbound's country manually (DE, NL…); auto — detect automatically""",
    "ob_added": "Outbound {} added: {}, {}, interface {}.",
    "ob_removed": "Outbound {} removed.",
    "ob_exists": "outbound {} already exists",
    "ob_not_found": "outbound {} not found",
    "ob_none": "No outbounds. Add one: {} outbound add NAME --conf FILE",
    "ob_too_many": "there are already {} outbounds: no more allowed",
    "ob_bad_conf": "invalid outbound config: {}",
    "ob_bad_value": "invalid outbound config: {} = {}",
    "ob_need_sections": "exactly one [Interface] and one [Peer] section are required",
    "ob_no_key": "missing {}",
    "ob_no_ipv4": "Address has no IPv4 address",
    "ob_dropped": ("not taken from the config: {} (the cascade sets routes itself, commands from the config are never "
                   "run)"),
    "help_cascade": """
  cascade [on|off [--to direct|OUTBOUND]]
                         cascade: clients reach the internet only through outbounds; when turning it off,
                         clients with the cascade route need a new place (--to, or a question in a terminal)""",
    "st_cascade": "Cascade",
    "cascade_off": "off",
    "cascade_on_v": "on, outbounds {}, up {}",
    "cascade_no_rules": "rules are not in place, clients may go out directly (restore: {} cascade on)",
    "cascade_rule_failed": "failed to set the cascade ip rule: {}",
    "cascade_blocks_vpn": ("{}; the VPN is not started so that clients do not go out directly (turn the cascade off: "
                           "{} cascade off)"),
    "cascade_no_outbounds": "no outbounds: add at least one first ({} outbound add NAME --conf FILE)",
    "cascade_nft_failed": "failed to set the cascade rules: {}",
    "cascade_turned_on": "Cascade is on: clients reach the internet only through outbounds.",
    "cascade_turned_off": "Cascade is off: clients reach the internet directly.",
    "cascade_some_down": "outbounds not up: {}; their connections are blocked (state: {} outbound list)",
    "ob_last_cascade": ("{0} is the last outbound and the cascade is on: without outbounds the cascade clients would "
                        "have no internet. Turn the cascade off first: {1} cascade off (it asks where to move the "
                        "clients)"),
    "help_balancer": """
  balancer [ping|random|roundrobin|load]   how an outbound is chosen for new connections""",
    "cfg_probe_targets": ("cascade outbound probe addresses (1–4 IPv4 addresses or host names, comma-separated, not "
                          "this server's addresses)"),
    "bal_mode_ping": "by ping (fastest)",
    "bal_mode_random": "random",
    "bal_mode_roundrobin": "round robin",
    "bal_mode_load": "by load (less traffic — more new connections)",
    "ob_share": "share {} %",
    "bal_show": "Balancer: {}; observer {}; probes: {}",
    "bal_observer_on": "running",
    "bal_observer_off": "not running",
    "bal_set": "Balancer mode: {}.",
    "bal_healed": "cascade rules were gone — restored",
    "bal_alive": "{}: alive again",
    "bal_targets": "probe addresses changed: {} — re-checking outbounds",
    "bal_dead": "{}: dead, new connections go through other outbounds",
    "bal_restart": "{}: dead for a while — restarting its service",
    "ob_alive": "alive",
    "ob_alive_ms": "alive, {} ms",
    "ob_dead": "dead",
    "cascade_alive_v": "alive {}",
    "cascade_no_observer": "observer is not running",
    "cascade_probing": "first check in progress",
    "cascade_selected_v": "selected {}",
    "ob_selected": "selected",
    "bal_selected": "fastest: {} ({} ms)",
    "bal_switched": "fastest is now {} ({} ms), was {} ({} ms)",
    "cascade_mode_v": "balancer: {}",
    "ob_q_remove": "Remove outbound {}?",
    "ob_line": "line {}",
    "ob_addr_conflict": "tunnel address {} is taken: {}",
    "ob_addr_clients": "the server's client subnet",
    "ob_addr_local": "an address of this server",
    "ob_conf_unreadable": "cannot read file {}: {}",
    "ob_not_regular": "not a regular file",
    "ob_too_big": "larger than {} KB",
    "ob_start_failed": "outbound {} added, but the tunnel did not start, see: journalctl -u {} -n 50",
    "ob_still_up": "interface {} did not stop, remove it manually: ip link del {}",
    "ob_kind_awg": "AmneziaWG",
    "ob_kind_wg": "WireGuard",
    "ob_down": "not running",
    "ob_renamed": "Outbound {} renamed to {} (same interface {}, the tunnel was not restarted).",
    "ob_renamed_clients": "Pinned clients ({}) stay with it: {}",
    "ob_rename_same": "the new name is the same as the old one: {}",
    "ob_geo_bad": "the country is a two-letter code (DE, NL, FI) or auto: {}",
    "ob_geo_set": "{}: country {} (set manually)",
    "ob_geo_auto": "{}: the country is detected automatically again (the services did not answer — will retry later)",
    "ob_geo_found": "{}: country {} (detected from the server IP)",
    "ob_header": ["NAME", "COUNTRY", "INTERFACE", "PROTOCOL", "SERVER", "STATE", "HANDSHAKE", "RECEIVED", "SENT",
                  "ADDED"],
    # client route
    "help_route": """
  route [NAME]           client routes: configured and what is in effect now
  route NAME [NAME ...] cascade|direct|OUTBOUND [--fallback blocked|cascade|direct]
                         change the route (several clients: all or nothing); the fallback is what to do
                         when the client's outbound is dead (blocked by default)
  route NAME [NAME ...] --fallback blocked|cascade|direct   change only the fallback""",
    "help_add_route": ("\n                         [--route cascade|direct|OUTBOUND] [--fallback "
                       "blocked|cascade|direct]"),
    "route_header": ["CLIENT", "ROUTE", "ON FAILURE", "NOW"],
    "list_route": "ROUTE",
    "route_mode_cascade": "cascade",
    "route_mode_direct": "direct",
    "route_mode_direct_long": "direct (from this server's address)",
    "route_mode_outbound": "outbound {}",
    "route_fb_blocked": "block",
    "route_fb_cascade": "cascade",
    "route_fb_direct": "direct",
    "route_now_blocked": "blocked",
    "route_reason_cascade_off": "cascade is off",
    "route_reason_all_dead": "all outbounds are dead",
    "route_reason_outbound_dead": "fallback: {} is dead",
    "route_reason_outbound_missing": "fallback: {} is missing",
    "route_set": "Route of {}: {}.",
    "route_set_fb": "Route of {}: {}, on failure: {}.",
    "route_now": "{}: now {}",
    "client_route": "Route: {}",
    "route_direct_warn": ("{} reaches the internet from this server's address, bypassing the cascade (NAT to the "
                          "internet is up to the server's rules)"),
    "route_fallback_direct_warn": "if {1} fails, client {0} will reach the internet from this server's address",
    "route_saved_inactive": ("{}: the cascade is off; the cascade route takes effect when it is on, until then the "
                             "client goes out directly"),
    "route_cascade_off_note": "The cascade is off: the cascade route takes effect when it is on (until then: direct).",
    "route_client_ambiguous": ("\"{0}\" is both a client and a route: unclear whether to change the fallback or set "
                               "the route. To change only the fallback, do not put it last"),
    "route_ambiguous": ("\"{0}\" is both a route and the name of an outbound from an earlier version; picking one "
                        "silently is not possible. Re-add outbound {0} under another name (see outbound list for the "
                        "commands) and try again"),
    "route_bad_value": "{} is not a valid route: cascade, direct or an outbound name",
    "route_ob_not_found": "outbound {} not found (available: {})",
    "route_fallback_needs_outbound": "a fallback (--fallback) is only for a client pinned to an outbound: {}",
    "route_no_ipv4": "client {} has no IPv4 address: its route has no effect",
    "route_overlap": "client {} has addresses overlapping another client with a special route: its route has no effect",
    "route_plan_failed": "client routes could not be read ({}): all clients use the common cascade flow",
    "ob_name_reserved": "the name {} is taken: cascade, direct and blocked are client routes. Choose another one",
    "ob_pinned": "clients are pinned to outbound {}: {}. Change their route first, for example: {} route {} cascade",
    "ob_pinned_n": "clients: {}",
    "ob_reserved_legacy": ("outbound {0} has the same name as a client route, so no client can be pinned to it. "
                           "Re-add it under another name: cp {1} /root/ob.conf; {2} outbound remove {0}; {2} outbound "
                           "add NEW_NAME --conf /root/ob.conf"),
    "cascade_off_pinned_v": ("off (the balancer is not running), clients pinned to outbounds: {}, their rules are in "
                             "place"),
    "cascade_no_rules_pinned": "rules are not in place, pinned clients may go out directly",
    "cascade_routes_v": "clients: direct {}, through their own outbound {}",
    "cascade_routes_blocked_v": "blocked {}",
    "cascade_routes_fb_v": "on fallback {}",
    "cascade_turned_on_direct": ("clients with the direct route: {}, they go out directly, bypassing the cascade "
                                 "(change: {} route NAME cascade)"),
    "cascade_turned_off_pinned": ("Cascade is off: the balancer is not running; clients pinned to outbounds ({}) go "
                                  "through their outbounds, the rest go out directly."),
    "cascade_off_need_to": ("clients with the cascade route: {}; say where they should go: {} cascade off --to "
                            "direct|OUTBOUND (the route changes permanently)"),
    "cascade_off_q_to": "Clients with the cascade route: {}. Where should they go? The route changes permanently.",
    "cascade_off_moved": "Route of {} clients changed to \"{}\".",
    "q_number": "Number",
    # --check
    "check_ok": "Check passed: {}; nothing was changed.",
    "check_nft_ok": "nft rules verified (nft -c)",
    "check_nft_none": "the cascade table is not needed",
    "check_nft_skipped": "nft rules are not affected",
    "check_nft_failed": "nft rules failed the check: {}",
    "check_unsupported": "--check is not supported for \"{}\" (supported: {})",
    "help_engine": "\n                         [--engine kernel|userspace|build]",
    "config_header": ["KEY", "VALUE", "DESCRIPTION"],
    "cfg_lang": "language: ru or en",
    "cfg_qr": "QR code in add and show: yes or no",
    "cfg_default_dns": "DNS for new clients",
    "cfg_keepalive": "PersistentKeepalive for new clients, seconds",
    "cfg_endpoint": "server address in new client configs",
    "cfg_collect_interval": "traffic snapshot interval: 30m, 1h, 12h, 1d (at least 5m)",
    "cfg_history_days": "keep traffic history, days (0 keeps everything)",
    "config_unknown_key": "unknown setting {}; available: {}",
    "config_bad_value": "invalid value {} = {}: {}",
    "config_set": "{} = {}",
    "client_renamed": "Client {} renamed to {}.",
    "client_reissued": "New keys issued for client {}: the old config no longer works.",
    "restore_no_file": "file {} not found",
    "restore_bad_archive": "{} does not look like a manager backup",
    "restored": "Restored from {}: {} clients.",
    "st_yes": "yes", "st_no": "no",
    "st_package": "Package", "st_service": "Service", "st_server": "Server", "st_clients": "Clients",
    "st_clients_v": "{} (online in the last 3 minutes: {})",
    "st_forward": "IP forwarding",
    "st_forward_override": "{} turns it off at boot",
    "st_ufw_none": "not installed", "st_ufw_on": "enabled", "st_ufw_off": "disabled",
    "st_port_rule": "port rule", "st_fwd_rule": "forward rule",
    "st_collect": "Traffic collection",
    "st_collect_v": "every {}, last snapshot {}, next check {}",
    "st_engine": "Engine",
    "q_engine_intro": "How to run AmneziaWG:",
    "engine_opt_kernel": "kernel module — the fastest (built on the server with DKMS: ~700 MB of disk, a few minutes)",
    "engine_opt_userspace": "amneziawg-go from the package (userspace) — no build",
    "engine_opt_build": "a fresh amneziawg-go build on the server (needs ~300 MB of RAM and a few minutes)",
    "engine_unavailable": "unavailable:",
    "kmod_checking": "Checking whether the kernel module can be built...",
    "engine_kernel": "kernel module",
    "engine_userspace": "userspace (amneziawg-go from the package)",
    "engine_build": "userspace (own amneziawg-go build)",
    "kmod_arch": "architecture {} is not supported",
    "kmod_container": "the server is a container ({}): kernel modules cannot be loaded in it",
    "kmod_modules_disabled": "loading kernel modules is disabled (kernel.modules_disabled = 1)",
    "kmod_secure_boot": "Secure Boot is on: the kernel will not load an unsigned module",
    "kmod_reboot_first": ("the kernel was updated but the server was not rebooted (running {}, installed {}): reboot "
                          "and try again"),
    "kmod_no_headers": "the repositories have no headers for kernel {} (package {})",
    "kmod_disk": "not enough disk space: {} MB free, {} MB needed",
    "kmod_no_source": "the package has no module sources ({})",
    "kmod_unsupported": "the kernel module cannot be built on this server:\n{}",
    "kmod_pkgs_note": "Build packages will be installed (kept to rebuild after kernel updates): {}",
    "kmod_installing_pkgs": "Installing packages: {}",
    "kmod_pkgs_failed": "could not install the build packages:\n{}",
    "kmod_building": "Building the amneziawg kernel module {} for kernel {} (a few minutes)...",
    "kmod_build_failed": "the kernel module failed to build:\n{}\nFull log: {}",
    "kmod_load_failed": "the module was built but failed to load:\n{}",
    "kmod_removed": "Kernel module removed.",
    "kmod_left_pkgs": ("Build packages (dkms, kernel headers, compiler) are kept: something else may use them. To "
                       "remove: apt purge dkms && apt autoremove"),
    "kmod_foreign": ("The amneziawg module is already installed by another package ({}): using it, not building our "
                     "own."),
    "kmod_setup_failed": "the kernel module is not used, amneziawg-go is running. Reason: {}",
    "kmod_upgraded": "A new kernel module version was built ({}); it takes effect after \"{} restart\" or a reboot.",
    "kmod_postinst_failed": ("the kernel module is not built: the VPN runs on amneziawg-go. To bring the module back: "
                             "{} engine kernel"),
    "q_engine_switch": "Switch to \"{}\"? The VPN restarts, connections drop for a few seconds.",
    "engine_build_failed": "the fresh amneziawg-go build failed, the engine was not changed",
    "engine_switched": "Done: running {}.",
    "engine_kernel_not_running": ("the module is built but the interface does not use it: see \"journalctl -u "
                                  "awg-manager@*\" and \"dkms status\""),
    "engine_foreign_kernel": ("a kernel module from another package is present ({}): awg-quick always prefers the "
                              "kernel module when there is one"),
    "st_kernel": "kernel {}",
    "st_kmod_not_built": "the module is not built for kernel {}",
    "st_kmod_not_loaded": "the module is not loaded",
    "st_kmod_fallback": ("the kernel module is selected, but {} — amneziawg-go is running. To rebuild: awg-manager "
                         "engine kernel"),
    "help_engine_cmd": "\n  engine [kernel|userspace|build]   how to run AmneziaWG: kernel module or userspace",
    "kmod_upgrade_failed": ("the new kernel module version ({}) failed to build, the previous one ({}) keeps working. "
                            "Build log: {}"),
    "st_firewall": "Firewall",
    "st_fw_none": "no ufw or firewalld",
    "st_fw_not_managed": "rules left alone (imported installation)",
    "st_fw_blocked": "⚠ manual rules block the VPN — see below",
    "fw_no_manager": "neither ufw nor firewalld found: no firewall rules were added",
    "firewalld_added": "firewalld: opened {}/udp, interface {} in the trusted zone (forwarding allowed)",
    "fw_blocks_input": "firewall {} ({}) drops incoming VPN packets: the port is not allowed",
    "fw_blocks_forward": "firewall {} ({}) blocks forwarding: clients will not reach the internet",
    "fw_hint_file": "  Add to chain {} of table {} in the rules file (usually /etc/nftables.conf):",
    "fw_hint_now": "  and apply the file (nft -f /etc/nftables.conf), or add right away, until the rules are reloaded:",
    "fw_hint_cmds": "  Run:",
    "fw_hint_save": "  and save the rules so they survive a reboot (for example, netfilter-persistent save).",
}

LANGS = {"ru": RU, "en": EN}
_current = {"lang": "en"}


def detect_default() -> str:
    loc = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    return "ru" if loc.startswith("ru") else "en"


def set_lang(lang: str):
    _current["lang"] = lang if lang in LANGS else "en"


def lang() -> str:
    return _current["lang"]


def t(key, *args):
    v = LANGS[_current["lang"]].get(key, key)
    if isinstance(v, str) and args:
        return v.format(*args)
    return v
