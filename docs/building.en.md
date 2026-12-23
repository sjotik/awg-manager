# Building the packages

**English** · [Русский](building.md)

Requires Docker. The AmneziaWG versions, the Go image and the updated Go dependencies (`GO_DEPS`) are pinned in `build/binaries.sh` and `build/kmod-src.sh`; the versions inside an installed package are listed in `/opt/awg-manager/VERSIONS`.

```bash
build/build.sh              # all packages into dist/
build/build.sh awg amd64    # a single package (wg | awg ARCH | panel)
```

- `amneziawg-go` is built statically (official Go image, `CGO_ENABLED=0`) and `awg` statically with musl, so the same binaries run on every supported system.
- Only the kernel module sources go into the package; the module itself is built on the server.

## Release signing

`update install` installs only releases signed with `SHA256SUMS.asc`. The key is a piece of text (keep it in a password manager together with its password); nothing stays on disk, gpg runs in a temporary container.

```bash
build/release-key.sh          # once: asks for a password, prints the key text; the public part goes to packaging/release-key.gpg
build/release-sign.sh vX.Y.Z  # after the release is published: asks for the key text and password, signs, uploads the .asc
build/release-sign.sh vX.Y.Z "$KEY" "$PASSWORD"   # the same without questions: key and password as arguments
```

## Kernel module patch

`build/kmod-patches/` contains the fix from [PR #265](https://github.com/amnezia-vpn/amneziawg-linux-kernel-module/pull/265) (issue [#259](https://github.com/amnezia-vpn/amneziawg-linux-kernel-module/issues/259)). Without it the module does not build on kernels with a partial `setup_udp_tunnel_sock` backport (Proxmox 7.0.14; the AmneziaWG release fixes only the Ubuntu 7.0.0-38 case): the patch checks the declared signatures instead of the kernel version. Applied patches are listed in `/opt/awg-manager/kmod/VERSION`. Once the fix lands in an AmneziaWG release, the patch should be dropped.
