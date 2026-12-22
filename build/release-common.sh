# shellcheck shell=bash
# Общее для release-key.sh и release-sign.sh: ключ и пароль — из аргументов или с клавиатуры, gpg — в контейнере.

ask_password() {        # ask_password [new]
    [[ -n "${RELEASE_SIGNING_PASSWORD:-}" ]] && return
    [[ -t 0 ]] || { echo "не передан пароль" >&2; exit 1; }
    read -rsp "пароль ключа: " RELEASE_SIGNING_PASSWORD; echo >&2
    if [[ "${1:-}" == new ]]; then
        local again; read -rsp "ещё раз: " again; echo >&2
        [[ "$again" == "$RELEASE_SIGNING_PASSWORD" ]] || { echo "пароли не совпали" >&2; exit 1; }
        [[ ${#RELEASE_SIGNING_PASSWORD} -ge 10 ]] || { echo "пароль короче 10 символов" >&2; exit 1; }
    fi
}

ask_key() {
    [[ -n "${RELEASE_SIGNING_KEY:-}" ]] && return
    [[ -t 0 ]] || { echo "не передан ключ" >&2; exit 1; }
    echo "вставьте текст ключа (от -----BEGIN до -----END) и нажмите Enter:" >&2
    local line
    RELEASE_SIGNING_KEY=""
    while IFS= read -r line; do
        RELEASE_SIGNING_KEY+="$line"$'\n'
        [[ "$line" == "-----END PGP PRIVATE KEY BLOCK-----" ]] && break
    done
}

# run_gpg 'команды' [каталог для /w]: временный контейнер, ключи в памяти (tmpfs); секреты передаются в него
# переменными окружения docker (-e ИМЯ без значения), а не в командной строке
run_gpg() {
    local mount=()
    [[ -n "${2:-}" ]] && mount=(-v "$2:/w")
    docker run --rm -i --network "${RELEASE_DOCKER_NET:-bridge}" --tmpfs /gnupg:mode=0700 -e GNUPGHOME=/gnupg \
        -e RELEASE_SIGNING_KEY -e RELEASE_SIGNING_PASSWORD ${mount[@]+"${mount[@]}"} debian:bookworm-slim bash -c "
        apt-get update -qq >/dev/null && apt-get install -y -qq gnupg >/dev/null 2>&1 || { echo 'gpg не установился' >&2; exit 1; }
        $1"
}
