#!/bin/bash
#
# Ключ подписи релизов — один раз. Ключ — это текст: храните его в менеджере паролей вместе с паролем.
# На диске ничего не остаётся: gpg работает во временном контейнере (Docker), каталог ключей — в памяти.
#
#   build/release-key.sh [ПАРОЛЬ]       создать ключ: выведет текст ключа (сохраните его), открытую часть
#                                       запишет в packaging/release-key.gpg (закоммитьте — она идёт в пакет)
#   build/release-key.sh public [КЛЮЧ]  записать открытую часть заново из текста ключа
# Не переданы — спросит в терминале.
#
set -euo pipefail
cd "$(dirname "$0")/.."
PUB="${RELEASE_PUBLIC_FILE:-packaging/release-key.gpg}"
UID_NAME="awg-manager release signing"
# shellcheck source=release-common.sh
source build/release-common.sh

ACTION="${1:-create}"
case "$ACTION" in create|public) shift || true ;; *) ACTION=create ;; esac
case "$ACTION" in
    create)
        RELEASE_SIGNING_PASSWORD="${1:-}"
        ask_password new
        export RELEASE_SIGNING_PASSWORD
        out=$(run_gpg "
            printf '%s' \"\$RELEASE_SIGNING_PASSWORD\" | gpg -q --batch --pinentry-mode loopback --passphrase-fd 0 \
                --quick-generate-key '$UID_NAME' ed25519 sign never 2>/dev/null
            gpg -q --export '$UID_NAME' | base64 -w0; echo
            printf '%s' \"\$RELEASE_SIGNING_PASSWORD\" | gpg -q --batch --pinentry-mode loopback --passphrase-fd 0 \
                --armor --export-secret-keys '$UID_NAME'
            gpg --fingerprint '$UID_NAME' >&2")
        head -n1 <<< "$out" | base64 -d > "$PUB"
        echo "открытая часть: $PUB — закоммитьте её" >&2
        echo "ниже — ТЕКСТ КЛЮЧА целиком (от BEGIN до END включительно): сохраните его в менеджере паролей" >&2
        echo >&2
        tail -n +2 <<< "$out"
        ;;
    public)
        RELEASE_SIGNING_KEY="${1:-}"
        ask_key
        export RELEASE_SIGNING_KEY
        run_gpg "printf '%s\n' \"\$RELEASE_SIGNING_KEY\" | gpg -q --batch --import 2>/dev/null
                 gpg -q --export | base64 -w0" | base64 -d > "$PUB"
        echo "открытая часть записана: $PUB" >&2
        ;;
    *) echo "использование: $0 [create|public]" >&2; exit 2 ;;
esac
