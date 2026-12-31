#!/usr/bin/env bash
# Test the actual archive, outside the checkout and the user's Xmake registry.
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "usage: $0 XUMI XUMI_XMAKE_ADDON_TAR_GZ" >&2
    exit 2
fi
compiler=$(realpath -e "$1")
work=$(mktemp -d "${RUNNER_TEMP:-/tmp}/xumi-xmake.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
tar -xzf "$2" --no-same-owner -C "$work"
curl --proto '=https' -fsSL --retry 3 --max-time 120 \
    https://github.com/xmake-io/xmake/releases/download/v3.1.3/xmake-bundle-v3.1.3.linux.x86_64 \
    -o "$work/xmake"
echo "7bafe5bfde5cd57bc961c4fd6fe1b8bc20b349ee02cdbc9b45d63f44daa621af  $work/xmake" | sha256sum --check --strict
chmod +x "$work/xmake"

libs=()
for lib in libncurses.so.6 libtinfo.so.6 libm.so.6 libc.so.6 libgcc_s.so.1; do
    file=/lib/x86_64-linux-gnu/$lib
    libs+=(--ro-bind "$(realpath -e "$file")" "$file")
done
bwrap --die-with-parent --unshare-all --clearenv --tmpfs /tmp --dev /dev --proc /proc \
    --dir /work --chdir /work --setenv HOME /work --setenv PATH /bin --setenv XUMI /bin/xumi \
    "${libs[@]}" --ro-bind "$(realpath -e /lib64/ld-linux-x86-64.so.2)" /lib64/ld-linux-x86-64.so.2 \
    --ro-bind "$compiler" /bin/xumi --ro-bind "$work/xmake" /bin/xmake \
    --ro-bind "$work/xumi-xmake-addon" /addon --ro-bind integrations/xmake/tests /tests \
    /bin/xmake lua /tests/test.lua /addon
