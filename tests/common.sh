# Shared test variables: test bed architecture and its package.
# shellcheck shell=bash
case "$(docker info --format '{{.Architecture}}' 2>/dev/null)" in
    aarch64|arm64) ARCH=arm64 ;;
    *)             ARCH=amd64 ;;
esac
ARCH_SUFFIX=all; [[ ${PROTO:-awg} == awg ]] && ARCH_SUFFIX=$ARCH
DEB=$(ls ../dist/"${PROTO:-awg}-manager"_*_"$ARCH_SUFFIX".deb 2>/dev/null | sort -V | tail -n 1)
[[ -n "$DEB" ]] || { echo "нет пакета ${PROTO:-awg}-manager под $ARCH_SUFFIX в dist/, соберите: build/build.sh"; exit 1; }
DEB_IN="/repo/dist/$(basename "$DEB")"
export ARCH DEB_IN
