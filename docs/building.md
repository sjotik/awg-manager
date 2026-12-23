# Сборка пакетов

[English](building.en.md) · **Русский**

Нужен Docker. Версии AmneziaWG, образ Go и обновлённые Go-зависимости (`GO_DEPS`) закреплены в `build/binaries.sh` и `build/kmod-src.sh`; версии в установленном пакете — в `/opt/awg-manager/VERSIONS`.

```bash
build/build.sh              # все пакеты в dist/
build/build.sh awg amd64    # один пакет (wg | awg ARCH | panel)
```

- `amneziawg-go` собирается статически (официальный образ Go, `CGO_ENABLED=0`), `awg` — статически на musl, поэтому одни бинарники работают на всех поддерживаемых системах.
- В пакет кладутся только исходники модуля ядра, сам модуль собирается на сервере.

## Подпись релизов

`update install` ставит только релизы с подписью `SHA256SUMS.asc`. Ключ — это текст (храните его в менеджере паролей вместе с паролем), на диске ничего не остаётся: gpg работает во временном контейнере.

```bash
build/release-key.sh          # один раз: спросит пароль, выведет текст ключа; открытая часть → packaging/release-key.gpg
build/release-sign.sh vX.Y.Z  # после публикации релиза: попросит текст ключа и пароль, подпишет, выложит .asc
build/release-sign.sh vX.Y.Z "$KEY" "$PASSWORD"   # то же без вопросов: ключ и пароль аргументами
```

## Заплатка к модулю ядра

В `build/kmod-patches/` лежит исправление из [PR #265](https://github.com/amnezia-vpn/amneziawg-linux-kernel-module/pull/265) (issue [#259](https://github.com/amnezia-vpn/amneziawg-linux-kernel-module/issues/259)). Без него модуль не собирается на ядрах с частичным бэкпортом `setup_udp_tunnel_sock` (Proxmox 7.0.14; в выпуске AmneziaWG исправлен только случай Ubuntu 7.0.0-38): заплатка проверяет объявленные сигнатуры, а не номер версии ядра. Список наложенных заплаток виден в `/opt/awg-manager/kmod/VERSION`. Когда исправление войдёт в релиз AmneziaWG, заплатку нужно убрать.
