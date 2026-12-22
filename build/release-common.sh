# shellcheck shell=bash
# Shared by release-key.sh and release-sign.sh: key and password from arguments or the keyboard, gpg in a container.

MIN_PASSWORD_LEN=10

ask_password() {        # ask_password [new]
    [[ -n "${RELEASE_SIGNING_PASSWORD:-}" ]] && return
    [[ -t 0 ]] || { echo "не передан пароль" >&2; exit 1; }
    read -rsp "пароль ключа: " RELEASE_SIGNING_PASSWORD; echo >&2
    if [[ "${1:-}" == new ]]; then
        local again; read -rsp "ещё раз: " again; echo >&2
        [[ "$again" == "$RELEASE_SIGNING_PASSWORD" ]] || { echo "пароли не совпали" >&2; exit 1; }
        [[ ${#RELEASE_SIGNING_PASSWORD} -ge $MIN_PASSWORD_LEN ]] || { echo "пароль короче $MIN_PASSWORD_LEN символов" >&2; exit 1; }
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

# run_gpg 'commands' [dir for /w]: throwaway container, keys in memory (tmpfs); secrets go in as docker
# environment variables (-e NAME without a value), never on the command line
run_gpg() {
    local mount=()
    [[ -n "${2:-}" ]] && mount=(-v "$2:/w")
    docker run --rm -i --network "${RELEASE_DOCKER_NET:-bridge}" --tmpfs /gnupg:mode=0700 -e GNUPGHOME=/gnupg \
        -e RELEASE_SIGNING_KEY -e RELEASE_SIGNING_PASSWORD ${mount[@]+"${mount[@]}"} debian:bookworm-slim bash -c "
        apt-get update -qq >/dev/null && apt-get install -y -qq gnupg >/dev/null 2>&1 || { echo 'gpg не установился' >&2; exit 1; }
        $1"
}
