"""Параметры и ограничения, общие для команд, помощника и веб-панели: одно место, чтобы менять их здесь,
а не искать числа по коду. Интерфейс панели получает нужные ему значения от сервера (/api/session → limits).
"""

import secrets

# ---------- вход в панель ----------
USER_MIN, USER_MAX = 3, 32                  # логин: латиница, цифры, . _ -
USER_PATTERN = rf"[A-Za-z0-9._-]{{{USER_MIN},{USER_MAX}}}"
PASSWORD_MIN, PASSWORD_MAX = 6, 200
GENERATED_PASSWORD_BYTES = 15               # пароль, придуманный командой login: ≈20 символов
SECRET_PATH_LEN = 22                        # секретный путь панели: ≈131 бит

# ---------- порты ----------
PORT_MIN, PORT_MAX = 1, 65535
PANEL_PORT_DEFAULT = 12345
PANEL_PORT_MIN = 1024                       # смена порта из панели: без привилегированных портов
RANDOM_PORT_FROM, RANDOM_PORT_TO = 20000, 60000     # свободный порт, если предложенный занят


# ---------- доступ к панели ----------
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")     # имена, на которые панель отвечает всегда (SSH-туннель)
ALLOW_MAX = 32                              # адресов и подсетей в списке доступа
TRIAL_SECONDS = 120                         # пробная смена режима или порта из панели: не подтвердили — откат
TRIAL_MIN, TRIAL_MAX = 30, 600

PANEL_DEFER_ENV = "AWGM_PANEL_DEFER"        # пакет панели ставит setup сервиса: режим задаст он сам

# ---------- сервисы: значения первичной настройки ----------
SERVICE_SUBNETS = ("10.66.66.0/24", "10.77.77.0/24", "10.88.88.0/24", "10.99.99.0/24", "10.55.55.0/24",
                   "10.44.44.0/24")         # первая, не пересекающаяся с уже настроенными
SERVICE_PORTS = {"wg": "51820", "awg": "51821"}
DEFAULT_DNS = "1.1.1.1"

# ---------- релизы: загрузка и установка ----------
RELEASE_TIMEOUT = 20                        # секунд на запрос к GitHub
RELEASE_MAX_DEB = 64 << 20
RELEASE_MAX_SMALL = 64 << 10                # SHA256SUMS и подпись
RELEASE_MAX_JSON = 1 << 20                  # ответ API релизов
SPACE_MARGIN = 50 << 20                     # запас свободного места сверх подсчитанного
INSTALL_TIMEOUT = "20min"                   # служба установки (systemd TimeoutStartSec)


def random_port() -> str:
    """Случайный порт из диапазона для занятых."""
    return str(RANDOM_PORT_FROM + secrets.randbelow(RANDOM_PORT_TO - RANDOM_PORT_FROM + 1))
