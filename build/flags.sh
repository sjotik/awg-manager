#!/bin/bash
#
# Country flags for the panel: PNG 48×36 from flag-icons (MIT, https://github.com/lipis/flag-icons).
# Coats of arms are invisible at 20×15 and such SVGs weigh up to 190 KB, hence raster. Two-letter codes only.
# Output: build/out/flags/{xx}.png and LICENSE
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=build/out/flags
FLAG_ICONS_VERSION="${FLAG_ICONS_VERSION:-7.9.0}"
[[ -s "$OUT/de.png" && -z "${FLAGS_REFRESH:-}" ]] && exit 0
rm -rf "$OUT" && mkdir -p "$OUT"
docker run --rm -v "$PWD/$OUT:/out" -e V="$FLAG_ICONS_VERSION" debian:bookworm-slim bash -ec '
apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends curl ca-certificates librsvg2-bin pngquant >/dev/null
cd /tmp && curl -fsSL "https://registry.npmjs.org/flag-icons/-/flag-icons-$V.tgz" | tar xz
for f in package/flags/4x3/??.svg; do
    c=$(basename "$f" .svg)
    rsvg-convert -w 48 -h 36 "$f" -o "/out/$c.png"
    pngquant --force --skip-if-larger --quality 60-95 --output "/out/$c.png" "/out/$c.png" 2>/dev/null || true
done
cp package/LICENSE /out/LICENSE
chown -R '"$(id -u):$(id -g)"' /out'
echo "flags: $(ls "$OUT"/*.png | wc -l | tr -d ' ') шт., $(du -sk "$OUT" | cut -f1) КБ"
