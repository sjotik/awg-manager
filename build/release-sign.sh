#!/bin/bash
#
# Подпись релиза: файл SHA256SUMS.asc, без него update install релиз не ставит.
#   build/release-sign.sh v0.3.0 [КЛЮЧ ПАРОЛЬ]   релиз на GitHub (после того как CI его выложил): скачать
#                                   SHA256SUMS и пакеты, сверить суммы, подписать, выложить SHA256SUMS.asc
#   build/release-sign.sh dist [КЛЮЧ ПАРОЛЬ]     свои пакеты в каталоге: посчитать SHA256SUMS, подписать
# КЛЮЧ — текст ключа целиком (в кавычках), ПАРОЛЬ — его пароль. Не переданы — спросит в терминале.
# Подпись проверяется открытым ключом из packaging/ — тем, что идёт в пакеты.
#
set -euo pipefail
cd "$(dirname "$0")/.."
TARGET="${1:?использование: $0 vX.Y.Z|КАТАЛОГ [КЛЮЧ ПАРОЛЬ]}"
RELEASE_SIGNING_KEY="${2:-}"
RELEASE_SIGNING_PASSWORD="${3:-}"
REPO="${RELEASE_REPO:-sjotik/awg-manager}"
PUB="${RELEASE_PUBLIC_FILE:-packaging/release-key.gpg}"
# shellcheck source=release-common.sh
source build/release-common.sh
[[ -s "$PUB" ]] || { echo "нет $PUB: build/release-key.sh" >&2; exit 1; }

if [[ -d "$TARGET" ]]; then
    dir=$(cd "$TARGET" && pwd); upload=""
    (cd "$dir" && rm -f SHA256SUMS SHA256SUMS.asc && shasum -a 256 *.deb > SHA256SUMS)
else
    dir=$(mktemp -d); upload=1; trap 'rm -rf "$dir"' EXIT
    gh release download "$TARGET" -R "$REPO" -p SHA256SUMS -p '*.deb' -D "$dir"
    (cd "$dir" && shasum -a 256 -c SHA256SUMS >/dev/null) || { echo "суммы не сходятся с файлами релиза — не подписываю" >&2; exit 1; }
fi
cp "$PUB" "$dir/.release-key.gpg"
ask_key; ask_password
export RELEASE_SIGNING_KEY RELEASE_SIGNING_PASSWORD
run_gpg "printf '%s\n' \"\$RELEASE_SIGNING_KEY\" | gpg -q --batch --import 2>/dev/null || { echo 'текст ключа не читается' >&2; exit 1; }
    printf '%s' \"\$RELEASE_SIGNING_PASSWORD\" | gpg -q --batch --yes --pinentry-mode loopback --passphrase-fd 0 \
        --armor --detach-sign -o /w/SHA256SUMS.asc /w/SHA256SUMS 2>/dev/null || { echo 'не подписалось: неверный пароль?' >&2; exit 1; }
    gpgv --keyring /w/.release-key.gpg /w/SHA256SUMS.asc /w/SHA256SUMS 2>/dev/null \
        || { echo 'подпись не проверяется ключом из packaging/: ключ не тот' >&2; rm -f /w/SHA256SUMS.asc; exit 1; }" "$dir"
rm -f "$dir/.release-key.gpg"
if [[ -n "$upload" ]]; then
    gh release upload "$TARGET" -R "$REPO" "$dir/SHA256SUMS.asc" --clobber
    echo "релиз $TARGET подписан: SHA256SUMS.asc выложен" >&2
else
    echo "подписано: $dir/SHA256SUMS.asc" >&2
fi
