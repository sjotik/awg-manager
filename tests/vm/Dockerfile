# QEMU for kernel module tests in a VM (software emulation without KVM)
FROM debian:trixie
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
        qemu-system-x86 qemu-utils cloud-image-utils openssh-client ovmf ca-certificates >/dev/null \
    && rm -rf /var/lib/apt/lists/*
