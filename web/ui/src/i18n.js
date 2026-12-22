// Строки интерфейса RU/EN и форматирование. Сообщения команд (ошибки CLI) приходят с сервера уже на выбранном языке.
import { reactive, watchEffect } from 'vue'

export const prefs = reactive({
  lang: localStorage.getItem('lang') || ((navigator.language || '').startsWith('ru') ? 'ru' : 'en'),
  theme: localStorage.getItem('theme') || 'auto',
})

const S = {
  ru: {
    app: 'Панель', signIn: 'Войти', password: 'Пароль', badPassword: 'Неверный пароль', badCredentials: 'Неверный логин или пароль', login: 'Логин', tooMany: 'Слишком много попыток, подождите несколько минут',
    signOut: 'Выйти', theme: { auto: 'Тема: как в системе', light: 'Тема: светлая', dark: 'Тема: тёмная' }, lang: 'English',
    nav: { overview: 'Обзор', clients: 'Клиенты', cascade: 'Каскад', traffic: 'Трафик', server: 'Сервер', docs: 'Документация' },
    updated: (s) => `обновлено ${s} с назад`, stale: 'нет связи с сервером', more: 'Ещё',
    // обзор
    attention: 'Внимание', service: 'Служба', running: 'работает', stopped: 'остановлена', clients: 'Клиенты', online: 'на связи',
    cascade: 'Каскад', traffic: 'Трафик', thisMonth: 'за текущий месяц', network: 'Сеть', aliveOf: (a, t) => `живы ${a} из ${t}`,
    off: 'выключен', on: 'включён', topology: 'Схема', all: 'Все', onlineOnly: 'На связи',
    att: {
      forward: 'Пересылка пакетов выключена — клиенты не выходят в интернет', ufwPort: 'В ufw нет правила для порта VPN',
      blocker: (b) => `Фаервол может мешать: ${b}`, kmod: 'Модуль ядра собран не под текущее ядро', foreign: 'Загружен чужой модуль amneziawg',
      rules: 'Правила каскада не применены', observer: 'Наблюдатель каскада не работает', allDead: 'Все outbound\'ы мертвы: клиенты каскада без интернета (утечки нет)',
      service: 'Служба VPN не работает',
    },
    // топология
    t: {
      server: 'сервер', balancer: 'балансер', internet: 'Интернет', viaOutbounds: 'через outbound\'ы', direct: 'напрямую',
      seesOutbound: (n) => `Сайты видят адрес ${n}`, seesServer: 'Сайты видят адрес этого сервера', blocked: 'заблокировано',
      noObserver: 'наблюдатель не работает', perConn: 'выбор на каждое соединение', group: (n, o) => `${n} · ${o} на связи`,
      cascadeOff: 'каскад выключен: outbound\'ы подняты, трафик не идёт', noClients: 'Добавить первого клиента',
      allDead: 'клиенты без интернета, утечки нет', pinned: 'закреплён', stopped: 'служба остановлена',
      legendCascade: 'каскад', legendPin: 'закреплён', legendDirect: 'напрямую', legendDead: 'мёртв',
    },
    hs: { online: 'на связи', recent: 'давно не было рукопожатия', never: 'рукопожатий не было' },
    // клиенты
    addClient: 'Новый клиент', name: 'Имя', ip: 'IP', lastSeen: 'Рукопожатие', down: 'Скачано', up: 'Отдано', total: 'Всего',
    route: 'Маршрут', created: 'Создан', search: 'Поиск по имени или IP', selected: (n) => `Выбрано: ${n}`, clear: 'Снять выбор',
    namePh: 'латиница, цифры, . _ -', nameRule: 'Латиница, цифры, точка, дефис, подчёркивание; до 32 символов, не с точки или дефиса',
    advanced: 'Дополнительно', ipAuto: 'IP (пусто — свободный)', dnsDefault: 'DNS (пусто — по умолчанию)', keepalive: 'Keepalive, с',
    noClients: 'Клиентов пока нет', noMatch: 'Никто не подходит под фильтр', imported: 'подхвачен: конфига нет',
    tabs: { connect: 'Подключение', route: 'Маршрут', traffic: 'Трафик', info: 'Сведения' },
    download: 'Скачать .conf', copy: 'Копировать', copied: 'Скопировано',
    rename: 'Переименовать', reissue: 'Новые ключи', remove: 'Удалить', newName: 'Новое имя',
    removeQ: (n) => `Удалить клиента ${n}? Его конфиг перестанет работать.`,
    removeManyQ: (n, list) => `Удалить клиентов (${n}): ${list}? Их конфиги перестанут работать.`,
    reissueQ: (n) => `Выпустить новые ключи для ${n}? Старый конфиг перестанет работать.`,
    selfWarn: 'Похоже, вы подключены к панели через этого клиента — после действия связь с панелью пропадёт.',
    typeToConfirm: (w) => `Чтобы подтвердить, введите «${w}»`,
    routeMode: { cascade: 'Каскад', direct: 'Напрямую', outbound: 'Через outbound' },
    routeHint: { cascade: 'балансер выбирает outbound', direct: 'с адреса этого сервера', outbound: 'всегда через выбранный outbound' },
    routeOff: { cascade: 'Каскад выключен', direct: '', outbound: 'Нет outbound’ов — добавьте их на странице «Каскад»' },
    dnsHint: 'Можно несколько через запятую: 1.1.1.1, 8.8.8.8',
    probesHelp: 'Адреса в интернете, до которых служба каскада раз в несколько секунд проверяет связь через каждый outbound. Ответил — outbound жив, по времени ответа считается задержка и выбирается самый быстрый. До 4 адресов через запятую — IPv4 или имя хоста (например, 1.1.1.1, example.com); имена сервер разрешает раз в 5 минут. Outbound жив, если ответил хотя бы один.',
    probePlaceholder: 'IPv4 или хост, например 1.1.1.1 или example.com', probeAdd: 'Добавить адрес', probeRemove: (p) => `Убрать ${p}`,
    probeBad: 'Нужен IPv4 или имя хоста', probeDup: 'Такой адрес уже есть', probeMax: (n) => `Не больше ${n} адресов`, probeLast: 'Нужен хотя бы один адрес',
    probesFail: 'туннель есть, пробы молчат',
    probesFailCard: 'Рукопожатие свежее — туннель работает, но адреса проб через него не отвечают. Обычно виноваты сами адреса (например, адрес тестовой сети) или запрет ICMP на выходе. Пока так, балансер этот outbound не использует.',
    probesCheck: 'Проверить адреса проб', probesFailShort: 'пробы молчат',
    probesFailHint: 'Рукопожатие свежее — туннель работает, но адреса проб через него не отвечают. Чаще виноваты сами адреса проб (например, адрес из тестовой сети) или запрет ICMP на выходе. Пока пробы молчат, балансер этот outbound не использует.',
    diagIntro: 'Проверки на случай, когда клиенты подключаются, а интернета у них нет. Наведите на «?» — там пояснение.',
    helpForwarding: 'Пересылка пакетов в ядре (net.ipv4.ip_forward): без неё сервер не передаёт трафик клиентов дальше — клиенты подключаются, но интернета нет. Включается при установке; «выключена» обычно значит, что её отключил другой файл настроек sysctl или образ хостера.',
    fixForwarding: 'Включить: sysctl -w net.ipv4.ip_forward=1 и найти файл в /etc/sysctl.d, который её выключает.',
    helpFirewall: 'Чем фильтруется трафик на сервере: ufw, firewalld или ничем. При включённом фаерволе нужны два правила: входящий UDP-порт VPN («порт») и пересылка трафика клиентов в интернет («пересылка»). Их добавляет сама программа. Выключенный фаервол ничего не блокирует — правила не нужны.',
    fwNone: 'не найден — трафик не фильтруется', fwInactive: 'выключен — ничего не блокирует, правила не нужны', fwPort: 'порт', fwForward: 'пересылка',
    fixFirewall: (p) => `Правила пропали — их вернёт переустановка пакета: apt install --reinstall ${p}`, fwBlockers: 'Мешает',
    helpBlockers: 'Найденные чужие правила или настройки, которые могут резать трафик клиентов: например, политика пересылки DROP без разрешающего правила.',
    helpCollect: 'По таймеру, раз в «Период сбора трафика» (Сервер → Настройки), служба записывает счётчики клиентов в историю. Из неё строятся страница «Трафик» и отчёт stats. Счётчики интерфейса обнуляются при перезапуске, поэтому история хранит накопленное.',
    helpLastCollect: (p) => `Когда был последний снимок. Если он давно не обновлялся — проверьте таймер: systemctl status ${p}-collect.timer`,
    docs: 'Документация',
    forgotPassword: (p) => `Забыли пароль? Задайте новый в терминале сервера, текущий там не нужен: ${p} web login`,
    showQr: 'QR-код', copyConfig: 'Скопировать конфиг', tipQr: 'Показать QR-код', tipCopy: 'Скопировать конфиг в буфер', tipRemove: 'Удалить клиента', obState: { alive: 'Работает', dead: 'Не отвечает', warn: 'Нет данных' },
    directWarn: 'Сайты увидят адрес этого сервера: это обходит защиту каскада от утечек',
    fallback: 'Если outbound недоступен', fb: { blocked: 'Заблокировать', cascade: 'Через каскад', direct: 'Напрямую' },
    routeNow: 'Сейчас', routeSoon: 'Маршрут клиента появится после обновления менеджера: пока все клиенты идут через каскад.',
    routeDefault: 'каскад (по умолчанию)', setRoute: 'Маршрут…', filterRoute: 'Маршрут',
    // каскад
    balancer: 'Балансер', modes: { ping: 'По пингу', random: 'Случайно', roundrobin: 'По кругу', load: 'По нагрузке' },
    modeHint: {
      ping: 'Все новые соединения — через самый быстрый живой outbound.', random: 'Новое соединение — на случайный живой outbound.',
      roundrobin: 'Новые TCP-соединения — по очереди.', load: 'Чем меньше трафика через outbound, тем больше новых соединений ему.',
    },
    probes: 'Адреса проб', outbounds: 'Outbound\'ы', addOutbound: 'Новый outbound', alive: 'жив', dead: 'мёртв', unknown: 'нет данных',
    notUp: 'туннель не поднят', selectedOb: 'выбран', latency: 'Задержка', share: 'Доля', handshake: 'Рукопожатие', pinnedN: (n) => `закреплено: ${n}`,
    obConf: 'Клиентский конфиг выходного сервера', fromFile: 'Из файла', noOutbounds: 'Outbound\'ов пока нет',
    removeObQ: (n) => `Удалить outbound ${n}?`, turnOn: 'Включить', turnOff: 'Выключить',
    cascadeOnQ: 'Включить каскад? Клиенты каскада будут выходить в интернет через outbound\'ы.',
    cascadeOffQ: 'Выключить каскад. Куда отправить клиентов, которые сейчас идут через каскад?',
    cascadeOffTo: 'Клиенты каскада пойдут', toDirect: 'напрямую с этого сервера',
    // трафик
    month: 'Месяц', collectNow: 'Собрать сейчас', noData: 'Нет данных за этот месяц', liveData: 'обновляется вживую', removed: 'удалён', perClient: 'По клиентам',
    // сервер
    services: 'Сервисы',
    svc: {
      switch: 'Сервис', addOther: 'второй сервис', title: 'Сервисы', welcome: 'Добро пожаловать',
      remove: 'Удалить сервис', removing: 'удаляется…', removeQ: (p) => `Удалить ${p}?`,
      removeWarn: 'Удаляется полностью: пакет, настройки, клиенты, ключи, outbound\'ы и история трафика. Клиенты перестанут подключаться. Отменить нельзя.',
      removeBackup: 'Скачать резервную копию и удалить', removeBackupHint: 'архив сохранится на этом компьютере, из него сервис можно восстановить',
      removePlain: 'Удалить без резервной копии', backupFailed: 'Резервная копия не скачалась — сервис не удалён',
      removed: (p) => `${p} удалён`, removeFailed: (l) => `Удалить не удалось, журнал на сервере: ${l}`,
      hint: 'Панель управляет обоими сервисами на этом сервере. Недостающий ставится из релиза проекта той же версии, что панель: подпись и контрольные суммы проверяются, место на диске — тоже.',
      welcomeHint: 'На сервере ещё нет настроенного VPN. Поставьте AmneziaWG (обход блокировок) или WireGuard — или оба: у каждого своя подсеть и порт.',
      notInstalled: 'не установлен', notConfigured: 'не настроен', install: 'Установить', setup: 'Настроить', open: 'Открыть', current: 'открыт',
      installing: 'устанавливается…', installQ: (p, v) => `Установить ${p}${v ? ' v' + v : ''}?`,
      installWarn: 'Пакет скачается с GitHub из релиза проекта, установка займёт около минуты. Работающий VPN не перезапускается.',
      installed: (p) => `${p} установлен`, ready: (p) => `${p} настроен и запущен`,
      setupTitle: (n) => `Настройка ${n}`, port: 'Порт (UDP)', iface: 'Сетевой интерфейс', endpoint: 'Адрес сервера для клиентов',
      setupHint: 'Значения подобраны так, чтобы не пересекаться с уже работающим сервисом; их можно поменять. Порт откроется в фаерволе.',
      setupGo: 'Настроить и запустить',
    },
    state: 'Состояние', engine: 'Движок', settings: 'Настройки', backups: 'Резервные копии', access: 'Доступ к панели', diagnostics: 'Диагностика',
    start: 'Запустить', stop: 'Остановить', restart: 'Перезапустить', restartQ: 'Перезапустить VPN? Все клиенты переподключатся.',
    stopQ: 'Остановить VPN? Все клиенты потеряют связь.', viaVpnWarn: 'Вы, похоже, в панели через этот VPN: связь с панелью оборвётся.',
    engineSet: (e) => `Переключить на ${e}`, engineQ: (e) => `Переключить движок на ${e}? VPN перезапустится.`,
    cfg: {
      endpoint: 'Адрес сервера для клиентов', default_dns: 'DNS для новых клиентов', keepalive: 'Keepalive, с',
      collect_interval: 'Период сбора трафика', history_days: 'Хранить историю, дней (0 — всегда)', probe_targets: 'Адреса проб каскада',
      lang: 'Язык сообщений в терминале', qr: 'QR в терминале',
    },
    cfgEndpointQ: 'Сменить адрес сервера? Он попадёт только в конфиги новых и перевыпущенных клиентов.',
    terminalOnly: 'Влияет только на вывод в терминале', renameOb: 'Переименовать (туннель не перезапускается)', obNameReserved: 'Это слово занято маршрутами клиентов', obNameTaken: 'Такое имя уже есть',
    geoNone: 'Страна не определена — задать вручную', geoChange: 'изменить', geoManual: 'задана вручную', geoPlaceholder: 'Страна или код (DE)',
    geoBad: 'Выберите страну из списка или введите двухбуквенный код', geoAuto: 'Авто', geoAutoHint: 'Снова определять автоматически',
    save: 'Сохранить', cancel: 'Отмена',
    discard: 'Отбросить', stay: 'Остаться',
    unsaved: 'Есть несохранённые изменения', changed: 'изменено',
    backupHint: 'Архив настроек, клиентов и истории трафика. Пароль панели в него не входит.', downloadBackup: 'Скачать архив',
    restore: 'Восстановить из архива…', restoreQ: 'Восстановить сервер из архива? Текущие настройки и клиенты будут заменены, VPN перезапустится.',
    changePassword: 'Логин и пароль', saveCredentials: 'Сохранить', oldPassword: 'Текущий пароль', newPassword: (n) => `Новый пароль (от ${n} символов; пусто — не менять)`, repeatPassword: 'Повторите',
    passwordChanged: 'Сохранено. Другие браузеры выйдут из панели.', badUser: (a, b) => `Логин: ${a}–${b} символа, латиница, цифры, . _ -`, mismatch: 'Пароли не совпадают', weak: 'Слишком короткий пароль', weakN: (a, b) => `Пароль — от ${a} до ${b} символов`,
    firstSetup: 'Создайте вход', firstSetupHint: 'Первый вход в панель: придумайте логин и пароль. Потом их можно сменить в «Сервер → Доступ к панели».',
    firstSetupGo: 'Создать и войти', alreadySet: 'Логин и пароль уже заданы — войдите',
    accessModeTitle: 'Режим и порт', accessLocal: 'Только 127.0.0.1', accessPublic: 'Из интернета (HTTPS)', port: 'Порт', apply: 'Применить',
    accessModeHelp: (d) => `Смена пробная: панель перезапустится на новом адресе, и у вас будет ${d}, чтобы открыть его и нажать «Подтвердить». Не подтвердили — через ${d} вернутся прежние настройки. Так нельзя отрезать себе доступ, если порт закрыт у хостера или нет SSH-туннеля.`,
    accessLocalHint: (p) => `Панель слушает только 127.0.0.1:${p}. Открывать через SSH-туннель: ssh -L ${p}:127.0.0.1:${p} root@сервер`,
    accessPublicHint: (p) => `Панель открыта из интернета на порту ${p}, только HTTPS. Порт откроется в фаерволе сервера; у хостера его, возможно, нужно открыть отдельно.`,
    accessPortBad: (a, b) => `Порт: число от ${a} до ${b}`, minutes: (n) => `${n} мин`,
    accessToPublicQ: (p, d) => `Открыть панель из интернета на порту ${p}? Панель перезапустится; откройте новый адрес и подтвердите в течение ${d}, иначе вернутся прежние настройки.`,
    accessToLocalQ: (p) => `Оставить панель только на 127.0.0.1:${p}? Из браузера напрямую она станет недоступна.`,
    accessLocalWarn: (p, d) => `Нужен SSH-туннель: ssh -L ${p}:127.0.0.1:${p} root@сервер. Через него откройте новый адрес и подтвердите в течение ${d} — иначе вернутся прежние настройки.`,
    accessSwitched: (d) => `Панель перезапускается. Откройте новый адрес и подтвердите смену в течение ${d}:`,
    accessTrial: (s) => `Новые настройки доступа к панели действуют пробно: подтвердите, иначе через ${s} с вернутся прежние.`,
    updTitle: 'Обновления', updCheck: 'Проверить обновления', updAvailable: (v) => `доступна v${v}`, updInstalled: (v) => `установлена v${v}`,
    updNotes: 'что нового', updInstall: 'Обновить', updLatest: (v) => `Установлена последняя версия: v${v}`,
    updChecked: (a) => `Последняя проверка: ${a}. Проверка идёт только по кнопке — сервер сам на GitHub не ходит.`,
    updNever: 'Обновления ещё не проверялись. Проверка идёт только по кнопке — сервер сам на GitHub не ходит.',
    updInstallQ: (v) => `Обновить до v${v}?`,
    updInstallWarn: 'Пакет скачается из релиза на GitHub; подпись автора и контрольная сумма проверяются до установки. Панель перезапустится, страница обновится сама. VPN и подключения клиентов не прерываются.',
    updInstalling: (v) => `Устанавливается v${v}… Панель перезапустится, страница обновится сама.`,
    updDone: (v) => `Установлена v${v}`, updFailed: (log) => `Обновление не установилось. Журнал на сервере: ${log}`,
    updUnsigned: 'Релиз ещё не подписан автором — установка станет доступна после подписи.',
    accessConfirm: 'Подтвердить', accessConfirmed: 'Настройки доступа подтверждены',
    allowTitle: 'Доступ по IP', allowAny: 'Сейчас панель открывается с любых адресов', allowOnly: 'Панель открывается только с этих адресов',
    allowHelp: 'IP-адреса или подсети (например 192.0.2.10 или 198.51.100.0/24). С других адресов соединение сбрасывается сразу — панель снаружи не видна вовсе. 127.0.0.1 разрешён всегда (вход через SSH-туннель). Пустой список — с любых адресов. Если ваш адрес сменится: в терминале сервера awg-manager web allow clear.',
    allowYou: (ip) => `ваш адрес: ${ip}`, allowAddMe: 'добавить', allowPlaceholder: 'IP или подсеть, например 192.0.2.10 или 198.51.100.0/24',
    allowBad: 'Нужен IPv4/IPv6-адрес или подсеть', allowLocksYou: (ip) => `В списке нет вашего адреса ${ip} — после сохранения вы потеряете доступ. Добавьте его.`,
    yes: 'Да', no: 'Нет', close: 'Закрыть', done: 'Готово', working: 'Выполняется…', reconnecting: 'Переподключение…',
    job: { restart: 'Перезапуск VPN', start: 'Запуск VPN', stop: 'Остановка VPN', engine: 'Смена движка', restore: 'Восстановление' },
    busyLocked: 'Сервер занят другой операцией (возможно, в терминале)', network: 'Сеть', ok: 'в порядке', notConfigured: 'Сервер ещё не настроен',
    notConfiguredHint: (p) => `Выполните в терминале: sudo ${p} setup`, version: 'Версия', interface: 'Интерфейс', subnet: 'Подсеть',
    forwarding: 'Пересылка', firewall: 'Фаервол', lastCollect: 'Последний сбор', nextCollect: 'Следующий сбор', never: 'никогда',
  },
  en: {
    app: 'Panel', signIn: 'Sign in', password: 'Password', badPassword: 'Wrong password', badCredentials: 'Wrong login or password', login: 'Login', tooMany: 'Too many attempts, wait a few minutes',
    signOut: 'Sign out', theme: { auto: 'Theme: system', light: 'Theme: light', dark: 'Theme: dark' }, lang: 'Русский',
    nav: { overview: 'Overview', clients: 'Clients', cascade: 'Cascade', traffic: 'Traffic', server: 'Server', docs: 'Documentation' },
    updated: (s) => `updated ${s} s ago`, stale: 'no connection to the server', more: 'More',
    attention: 'Attention', service: 'Service', running: 'running', stopped: 'stopped', clients: 'Clients', online: 'online',
    cascade: 'Cascade', traffic: 'Traffic', thisMonth: 'current month', network: 'Network', aliveOf: (a, t) => `${a} of ${t} alive`,
    off: 'off', on: 'on', topology: 'Map', all: 'All', onlineOnly: 'Online',
    att: {
      forward: 'Packet forwarding is off — clients cannot reach the internet', ufwPort: 'ufw has no rule for the VPN port',
      blocker: (b) => `Firewall may interfere: ${b}`, kmod: 'Kernel module is not built for the running kernel', foreign: 'A foreign amneziawg module is loaded',
      rules: 'Cascade rules are not applied', observer: 'Cascade observer is not running', allDead: 'All outbounds are dead: cascade clients have no internet (no leak)',
      service: 'VPN service is not running',
    },
    t: {
      server: 'server', balancer: 'balancer', internet: 'Internet', viaOutbounds: 'via outbounds', direct: 'direct',
      seesOutbound: (n) => `Sites see the address of ${n}`, seesServer: 'Sites see this server\'s address', blocked: 'blocked',
      noObserver: 'observer not running', perConn: 'chosen per connection', group: (n, o) => `${n} · ${o} online`,
      cascadeOff: 'cascade off: outbounds are up, no traffic', noClients: 'Add the first client',
      allDead: 'clients have no internet, no leak', pinned: 'pinned', stopped: 'service stopped',
      legendCascade: 'cascade', legendPin: 'pinned', legendDirect: 'direct', legendDead: 'dead',
    },
    hs: { online: 'online', recent: 'no recent handshake', never: 'no handshakes yet' },
    addClient: 'New client', name: 'Name', ip: 'IP', lastSeen: 'Handshake', down: 'Downloaded', up: 'Uploaded', total: 'Total',
    route: 'Route', created: 'Created', search: 'Search by name or IP', selected: (n) => `Selected: ${n}`, clear: 'Clear selection',
    namePh: 'latin letters, digits, . _ -', nameRule: 'Latin letters, digits, dot, dash, underscore; up to 32 chars, not starting with a dot or dash',
    advanced: 'Advanced', ipAuto: 'IP (empty — next free)', dnsDefault: 'DNS (empty — default)', keepalive: 'Keepalive, s',
    noClients: 'No clients yet', noMatch: 'Nobody matches the filter', imported: 'imported: no config',
    tabs: { connect: 'Connect', route: 'Route', traffic: 'Traffic', info: 'Details' },
    download: 'Download .conf', copy: 'Copy', copied: 'Copied',
    rename: 'Rename', reissue: 'New keys', remove: 'Remove', newName: 'New name',
    removeQ: (n) => `Remove client ${n}? Its config will stop working.`,
    removeManyQ: (n, list) => `Remove ${n} clients: ${list}? Their configs will stop working.`,
    reissueQ: (n) => `Issue new keys for ${n}? The old config will stop working.`,
    selfWarn: 'You seem to be connected to the panel through this client — you will lose the panel after this.',
    typeToConfirm: (w) => `Type “${w}” to confirm`,
    routeMode: { cascade: 'Cascade', direct: 'Direct', outbound: 'Via outbound' },
    routeHint: { cascade: 'the balancer picks an outbound', direct: 'from this server’s address', outbound: 'always through the chosen outbound' },
    routeOff: { cascade: 'The cascade is off', direct: '', outbound: 'No outbounds — add them on the Cascade page' },
    dnsHint: 'Several, comma-separated: 1.1.1.1, 8.8.8.8',
    probesHelp: 'Internet addresses the cascade service pings through every outbound every few seconds. An answer means the outbound is alive; the reply time gives the latency used to pick the fastest. Up to 4, comma-separated — IPv4 or host name (e.g. 1.1.1.1, example.com); the server resolves names every 5 minutes. An outbound is alive if at least one answers.',
    probePlaceholder: 'IPv4 or host, e.g. 1.1.1.1 or example.com', probeAdd: 'Add address', probeRemove: (p) => `Remove ${p}`,
    probeBad: 'An IPv4 address or host name is needed', probeDup: 'Already in the list', probeMax: (n) => `At most ${n} addresses`, probeLast: 'At least one address is needed',
    probesFail: 'tunnel up, probes silent',
    probesFailCard: 'The handshake is fresh, so the tunnel works, but the probe addresses do not answer through it. Usually the addresses themselves are at fault (e.g. a test-network address) or ICMP is blocked at the exit. Until then the balancer does not use this outbound.',
    probesCheck: 'Check probe addresses', probesFailShort: 'probes silent',
    probesFailHint: 'The handshake is fresh, so the tunnel works, but the probe addresses do not answer through it. Usually the probe addresses are at fault (e.g. a test-network address) or ICMP is blocked at the exit. While probes are silent, the balancer does not use this outbound.',
    diagIntro: 'Checks for when clients connect but have no internet. Hover the «?» for an explanation.',
    helpForwarding: 'Kernel packet forwarding (net.ipv4.ip_forward): without it the server does not pass client traffic on — clients connect but have no internet. It is enabled at install; «off» usually means another sysctl file or the hosting image turned it off.',
    fixForwarding: 'Enable: sysctl -w net.ipv4.ip_forward=1 and find the file in /etc/sysctl.d that disables it.',
    helpFirewall: 'What filters traffic on the server: ufw, firewalld or nothing. With an active firewall two rules are needed: the incoming VPN UDP port («port») and forwarding of client traffic to the internet («forward»). The program adds them itself. An inactive firewall blocks nothing — no rules needed.',
    fwNone: 'not found — traffic is not filtered', fwInactive: 'inactive — blocks nothing, no rules needed', fwPort: 'port', fwForward: 'forward',
    fixFirewall: (p) => `Rules are missing — reinstalling the package restores them: apt install --reinstall ${p}`, fwBlockers: 'In the way',
    helpBlockers: 'Foreign rules or settings found that may cut client traffic: e.g. a DROP forward policy without an allowing rule.',
    helpCollect: 'On a timer, once per «Traffic collection period» (Server → Settings), the service saves client counters to history. The Traffic page and the stats report are built from it. Interface counters reset on restart, so history keeps the totals.',
    helpLastCollect: (p) => `When the last snapshot was taken. If it has not updated for long, check the timer: systemctl status ${p}-collect.timer`,
    docs: 'Documentation',
    forgotPassword: (p) => `Forgot the password? Set a new one in the server terminal, no current password needed: ${p} web login`,
    showQr: 'QR code', copyConfig: 'Copy config', tipQr: 'Show QR code', tipCopy: 'Copy config to clipboard', tipRemove: 'Delete client', obState: { alive: 'Working', dead: 'Not responding', warn: 'No data' },
    directWarn: 'Sites will see this server\'s address: this bypasses the cascade leak protection',
    fallback: 'If the outbound is unavailable', fb: { blocked: 'Block', cascade: 'Via cascade', direct: 'Direct' },
    routeNow: 'Now', routeSoon: 'Per-client routes arrive with the next manager update: for now every client goes through the cascade.',
    routeDefault: 'cascade (default)', setRoute: 'Route…', filterRoute: 'Route',
    balancer: 'Balancer', modes: { ping: 'By ping', random: 'Random', roundrobin: 'Round robin', load: 'By load' },
    modeHint: {
      ping: 'All new connections go through the fastest live outbound.', random: 'Each new connection goes to a random live outbound.',
      roundrobin: 'New TCP connections take turns.', load: 'The less traffic an outbound carries, the more new connections it gets.',
    },
    probes: 'Probe addresses', outbounds: 'Outbounds', addOutbound: 'New outbound', alive: 'alive', dead: 'dead', unknown: 'no data',
    notUp: 'tunnel is down', selectedOb: 'selected', latency: 'Latency', share: 'Share', handshake: 'Handshake', pinnedN: (n) => `pinned: ${n}`,
    obConf: 'Client config of the exit server', fromFile: 'From file', noOutbounds: 'No outbounds yet',
    removeObQ: (n) => `Remove outbound ${n}?`, turnOn: 'Turn on', turnOff: 'Turn off',
    cascadeOnQ: 'Turn the cascade on? Cascade clients will reach the internet through outbounds.',
    cascadeOffQ: 'Turn the cascade off. Where should clients currently on the cascade go?',
    cascadeOffTo: 'Cascade clients go', toDirect: 'directly from this server',
    month: 'Month', collectNow: 'Collect now', noData: 'No data for this month', liveData: 'updated live', removed: 'removed', perClient: 'Per client',
    services: 'Services',
    svc: {
      switch: 'Service', addOther: 'second service', title: 'Services', welcome: 'Welcome',
      remove: 'Remove the service', removing: 'removing…', removeQ: (p) => `Remove ${p}?`,
      removeWarn: 'Everything is removed: the package, settings, clients, keys, outbounds and traffic history. Clients stop connecting. This cannot be undone.',
      removeBackup: 'Download a backup and remove', removeBackupHint: 'the archive is saved on this computer; the service can be restored from it',
      removePlain: 'Remove without a backup', backupFailed: 'The backup was not downloaded — the service was not removed',
      removed: (p) => `${p} removed`, removeFailed: (l) => `Removal failed, log on the server: ${l}`,
      hint: 'The panel manages both services on this server. A missing one is installed from the project release of the same version as the panel: the signature, checksums and disk space are checked.',
      welcomeHint: 'There is no VPN set up on this server yet. Install AmneziaWG (gets around blocking) or WireGuard — or both: each has its own subnet and port.',
      notInstalled: 'not installed', notConfigured: 'not set up', install: 'Install', setup: 'Set up', open: 'Open', current: 'open',
      installing: 'installing…', installQ: (p, v) => `Install ${p}${v ? ' v' + v : ''}?`,
      installWarn: 'The package is downloaded from the project release on GitHub; installing takes about a minute. A running VPN is not restarted.',
      installed: (p) => `${p} installed`, ready: (p) => `${p} is set up and running`,
      setupTitle: (n) => `Set up ${n}`, port: 'Port (UDP)', iface: 'Network interface', endpoint: 'Server address for clients',
      setupHint: 'The values do not overlap with a service already running; you can change them. The port is opened in the firewall.',
      setupGo: 'Set up and start',
    },
    state: 'State', engine: 'Engine', settings: 'Settings', backups: 'Backups', access: 'Panel access', diagnostics: 'Diagnostics',
    start: 'Start', stop: 'Stop', restart: 'Restart', restartQ: 'Restart the VPN? All clients will reconnect.',
    stopQ: 'Stop the VPN? All clients will lose connection.', viaVpnWarn: 'You seem to use the panel through this VPN: the panel will disconnect.',
    engineSet: (e) => `Switch to ${e}`, engineQ: (e) => `Switch the engine to ${e}? The VPN will restart.`,
    cfg: {
      endpoint: 'Server address for clients', default_dns: 'DNS for new clients', keepalive: 'Keepalive, s',
      collect_interval: 'Traffic collection interval', history_days: 'Keep history, days (0 = forever)', probe_targets: 'Cascade probe addresses',
      lang: 'Terminal message language', qr: 'QR in the terminal',
    },
    cfgEndpointQ: 'Change the server address? It goes only into configs of new and reissued clients.',
    terminalOnly: 'Affects terminal output only', renameOb: 'Rename (the tunnel is not restarted)', obNameReserved: 'This word is reserved for client routes', obNameTaken: 'This name is taken',
    geoNone: 'Country unknown — set it manually', geoChange: 'change', geoManual: 'set manually', geoPlaceholder: 'Country or code (DE)',
    geoBad: 'Pick a country from the list or type a two-letter code', geoAuto: 'Auto', geoAutoHint: 'Detect automatically again',
    save: 'Save', cancel: 'Cancel',
    discard: 'Discard', stay: 'Stay',
    unsaved: 'You have unsaved changes', changed: 'changed',
    backupHint: 'Archive of settings, clients and traffic history. The panel password is not included.', downloadBackup: 'Download archive',
    restore: 'Restore from archive…', restoreQ: 'Restore the server from this archive? Current settings and clients will be replaced, the VPN restarts.',
    changePassword: 'Login and password', saveCredentials: 'Save', oldPassword: 'Current password', newPassword: (n) => `New password (${n}+ chars; empty — keep)`, repeatPassword: 'Repeat',
    passwordChanged: 'Saved. Other browsers are signed out.', badUser: (a, b) => `Login: ${a}–${b} chars, Latin letters, digits, . _ -`, mismatch: 'Passwords do not match', weak: 'Password is too short', weakN: (a, b) => `The password must be ${a} to ${b} characters`,
    firstSetup: 'Create your sign-in', firstSetupHint: 'First visit to the panel: choose a login and password. You can change them later in Server → Panel access.',
    firstSetupGo: 'Create and sign in', alreadySet: 'The login and password are already set — sign in',
    accessModeTitle: 'Mode and port', accessLocal: '127.0.0.1 only', accessPublic: 'From the internet (HTTPS)', port: 'Port', apply: 'Apply',
    accessModeHelp: (d) => `The change is a trial: the panel restarts at the new address, and you have ${d} to open it and press "Confirm". If you do not, the previous settings come back after ${d}. This way you cannot lock yourself out if the port is closed at the hosting provider or there is no SSH tunnel.`,
    accessLocalHint: (p) => `The panel listens on 127.0.0.1:${p} only. Open it through an SSH tunnel: ssh -L ${p}:127.0.0.1:${p} root@server`,
    accessPublicHint: (p) => `The panel is reachable from the internet on port ${p}, HTTPS only. The port is opened in the server firewall; your hosting provider may need it opened separately.`,
    accessPortBad: (a, b) => `Port: a number from ${a} to ${b}`, minutes: (n) => `${n} min`,
    accessToPublicQ: (p, d) => `Open the panel from the internet on port ${p}? The panel restarts; open the new address and confirm within ${d}, otherwise the previous settings come back.`,
    accessToLocalQ: (p) => `Keep the panel on 127.0.0.1:${p} only? It will no longer be reachable from the browser directly.`,
    accessLocalWarn: (p, d) => `You need an SSH tunnel: ssh -L ${p}:127.0.0.1:${p} root@server. Open the new address through it and confirm within ${d}, otherwise the previous settings come back.`,
    accessSwitched: (d) => `The panel is restarting. Open the new address and confirm the change within ${d}:`,
    accessTrial: (s) => `The new panel access settings are a trial: confirm them, or the previous ones come back in ${s} s.`,
    updTitle: 'Updates', updCheck: 'Check for updates', updAvailable: (v) => `v${v} available`, updInstalled: (v) => `v${v} installed`,
    updNotes: "what's new", updInstall: 'Update', updLatest: (v) => `The latest version is installed: v${v}`,
    updChecked: (a) => `Last check: ${a}. Checks run only on the button; the server never contacts GitHub by itself.`,
    updNever: 'Updates have not been checked yet. Checks run only on the button; the server never contacts GitHub by itself.',
    updInstallQ: (v) => `Update to v${v}?`,
    updInstallWarn: "The package is downloaded from the GitHub release; the author's signature and the checksum are verified before installing. The panel restarts and the page reloads by itself. The VPN and client connections are not interrupted.",
    updInstalling: (v) => `Installing v${v}… The panel restarts and the page reloads by itself.`,
    updDone: (v) => `v${v} installed`, updFailed: (log) => `The update failed. Log on the server: ${log}`,
    updUnsigned: 'The release is not signed by the author yet; installing becomes available once it is.',
    accessConfirm: 'Confirm', accessConfirmed: 'Access settings confirmed',
    allowTitle: 'Access by IP', allowAny: 'The panel currently opens from any address', allowOnly: 'The panel opens only from these addresses',
    allowHelp: 'IP addresses or subnets (e.g. 192.0.2.10 or 198.51.100.0/24). Connections from other addresses are dropped at once, so the panel is invisible from outside. 127.0.0.1 is always allowed (sign-in through an SSH tunnel). An empty list means any address. If your address changes, run awg-manager web allow clear in the server terminal.',
    allowYou: (ip) => `your address: ${ip}`, allowAddMe: 'add', allowPlaceholder: 'IP or subnet, e.g. 192.0.2.10 or 198.51.100.0/24',
    allowBad: 'An IPv4/IPv6 address or subnet is needed', allowLocksYou: (ip) => `Your address ${ip} is not in the list; saving would lock you out. Add it.`,
    yes: 'Yes', no: 'No', close: 'Close', done: 'Done', working: 'Working…', reconnecting: 'Reconnecting…',
    job: { restart: 'Restarting the VPN', start: 'Starting the VPN', stop: 'Stopping the VPN', engine: 'Switching engine', restore: 'Restoring' },
    busyLocked: 'The server is busy with another operation (maybe in the terminal)', ok: 'fine', notConfigured: 'The server is not set up yet',
    notConfiguredHint: (p) => `Run in the terminal: sudo ${p} setup`, version: 'Version', interface: 'Interface', subnet: 'Subnet',
    forwarding: 'Forwarding', firewall: 'Firewall', lastCollect: 'Last collection', nextCollect: 'Next collection', never: 'never',
  },
}

export function t(key, ...args) {
  const v = key.split('.').reduce((o, k) => (o == null ? o : o[k]), S[prefs.lang]) ?? key
  return typeof v === 'function' ? v(...args) : v
}

const UNITS = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
export function bytes(n) {
  if (n == null) return '—'
  let i = 0
  while (n >= 1024 && i < UNITS.length - 1) { n /= 1024; i++ }
  return i === 0 ? `${n} B` : `${n.toFixed(n < 10 ? 2 : 1)} ${UNITS[i]}`
}

export function ago(unix) {
  if (!unix) return t('never')
  const s = Math.max(0, Math.floor(Date.now() / 1000 - unix))
  const rtf = new Intl.RelativeTimeFormat(prefs.lang, { numeric: 'auto', style: 'short' })
  if (s < 60) return rtf.format(-s, 'second')
  if (s < 3600) return rtf.format(-Math.floor(s / 60), 'minute')
  if (s < 86400) return rtf.format(-Math.floor(s / 3600), 'hour')
  return rtf.format(-Math.floor(s / 86400), 'day')
}

// рукопожатие клиента: online < 180 с (как в CLI), recent < суток, иначе never
export function hsState(unix) {
  if (!unix) return 'never'
  const s = Date.now() / 1000 - unix
  return s < 180 ? 'online' : s < 86400 ? 'recent' : 'never'
}

// тема и язык применяются к <html>
const media = matchMedia('(prefers-color-scheme: dark)')
function applyTheme() {
  const dark = prefs.theme === 'dark' || (prefs.theme === 'auto' && media.matches)
  document.documentElement.classList.toggle('dark', dark)
}
media.addEventListener('change', applyTheme)
watchEffect(() => {
  localStorage.setItem('lang', prefs.lang)
  localStorage.setItem('theme', prefs.theme)
  document.documentElement.lang = prefs.lang
  applyTheme()
})
document.addEventListener('visibilitychange', () => document.documentElement.classList.toggle('paused', document.hidden))
