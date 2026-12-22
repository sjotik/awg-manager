#!/bin/bash
#
# VM for kernel module tests: QEMU in a Docker container.
#   tests/vm/vm.sh up [image.qcow2]   start the VM (overlay disk, the image stays unchanged)
#   tests/vm/vm.sh ssh COMMAND        run a command in the VM as root
#   tests/vm/vm.sh reboot             reboot and wait for ssh
#   tests/vm/vm.sh down               stop and remove
# VM_MEM=512: memory in MB (default 2048).
# With /dev/kvm (Linux, GitHub Actions) hardware acceleration, otherwise slow software emulation.
set -uo pipefail
cd "$(dirname "$0")" || exit 1
NAME=vpnm-vm
CACHE="$PWD/cache"
IMG="${2:-$CACHE/debian-13-genericcloud-amd64.qcow2}"

vssh() { docker exec -i $NAME ssh -q -p 2222 -i /cache/key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10 -o ServerAliveInterval=15 root@127.0.0.1 "$@"; }

wait_ssh() {

    for _ in $(seq 1 "${1:-120}"); do
        # timeout inside the container: ssh may accept and hang while sshd is still starting
        docker exec $NAME timeout 20 ssh -q -p 2222 -i /cache/key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
            -o ConnectTimeout=10 root@127.0.0.1 true 2>/dev/null && return 0
        docker exec $NAME pgrep -x qemu-system-x86_64 >/dev/null 2>&1 \
            || docker exec $NAME bash -c 'grep -lq qemu-system /proc/[0-9]*/cmdline 2>/dev/null' \
            || { echo "QEMU не запущен:" >&2; docker exec $NAME cat /tmp/qemu.err >&2; return 1; }
        sleep 5
    done
    echo "ВМ не ответила по ssh" >&2
    return 1
}

case "${1:-}" in
    up)
        [[ -f $CACHE/key ]] || ssh-keygen -q -t ed25519 -N '' -f "$CACHE/key"
        docker rm -f $NAME >/dev/null 2>&1
        kvm=(); [[ -e /dev/kvm ]] && kvm=(--device /dev/kvm)
        docker run -d --name $NAME ${kvm[@]+"${kvm[@]}"} -v "$CACHE:/cache" -v "$(cd ../.. && pwd)/dist:/dist:ro" vpnm-qemu sleep infinity >/dev/null || exit 1
        docker exec -i $NAME bash -euo pipefail -s "$(basename "$IMG")" <<'IN'
cd /cache
cat > /tmp/user-data <<UD
#cloud-config
disable_root: false
ssh_pwauth: false
users:
  - name: root
    ssh_authorized_keys: ["$(cat /cache/key.pub)"]
UD
printf 'instance-id: vpnm-vm\nlocal-hostname: vpnm-vm\n' > /tmp/meta-data
cloud-localds /tmp/seed.iso /tmp/user-data /tmp/meta-data
# image size plus 4 GB: a fixed size below the image (10 GB on Rocky/Alma) would cut the system partition
qemu-img create -q -f qcow2 -F qcow2 -b /cache/$1 /tmp/disk.qcow2
qemu-img resize -q /tmp/disk.qcow2 +4G
IN
        # a separate docker exec -d: a process from a plain exec dies with it
        docker exec -d -e VM_MEM="${VM_MEM:-2048}" $NAME bash -c 'accel=tcg,thread=multi; cpu=max; [[ -e /dev/kvm ]] && { accel=kvm; cpu=host; }
            exec qemu-system-x86_64 -machine q35 -accel $accel -cpu $cpu -smp 4 -m ${VM_MEM:-2048} \
                -drive file=/tmp/disk.qcow2,if=virtio -drive file=/tmp/seed.iso,if=virtio,format=raw \
                -netdev user,id=n0,hostfwd=tcp:127.0.0.1:2222-:22 -device virtio-net-pci,netdev=n0 \
                -display none -serial file:/tmp/console.log >/tmp/qemu.err 2>&1'
        wait_ssh 180
        ;;
    ssh)    shift; vssh "$@" ;;
    reboot) vssh 'systemctl reboot' >/dev/null 2>&1; sleep 20; wait_ssh 120 ;;
    console) docker exec $NAME tail -n "${2:-40}" /tmp/console.log ;;
    down)   docker rm -f $NAME >/dev/null 2>&1; true ;;
    *)      echo "usage: $0 up [образ] | ssh КОМАНДА | reboot | console | down"; exit 2 ;;
esac
