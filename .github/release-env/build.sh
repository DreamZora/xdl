#!/usr/bin/env bash
# Build from a clean copy, without giving the builder the runner's credentials.
set -euo pipefail

if [[ $# != 2 || ! $1 =~ ^[0-9a-f]{64}$ || $1 != "$(git rev-parse HEAD)" ]]; then
    echo 'usage: .github/release-env/build.sh FULL_HEAD_COMMIT NEW_DIRECTORY' >&2
    exit 2
fi
rev=$1
out=$(realpath -m -- "$2")
if [[ -e "$out" || -L "$2" ]]; then
    echo "output already exists: $out" >&2
    exit 2
fi

rust=$(rustc --print sysroot)
test -s "$rust/share/doc/rust/COPYRIGHT-library.html"
work=$(mktemp -d "${RUNNER_TEMP:-/tmp}/xumi-release.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work"/{context,glibc,tmp/home}
cp /etc/ssl/certs/ca-certificates.crt "$work/context/"
git clone -q --local --no-hardlinks --no-checkout . "$work/source"
cd "$work/source"
git checkout -q --detach "$rev"
PATH="$rust/bin:$PATH" CARGO_HOME="$work/cargo" cargo fetch --locked

# Use the same Ubuntu snapshot for the linker and the corresponding sources.
# experiments.alpha authenticates every source against the release BOM.
snapshot=20261227T000000Z
libc=$(python3 -B - "$snapshot" "$work/glibc" <<'PY'
from pathlib import Path
import subprocess
import sys

from experiments.release_bom import LIBC, SOURCES

base = f"https://snapshot.ubuntu.com/ubuntu/{sys.argv[1]}/pool/main/g/glibc"
for name in SOURCES:
    subprocess.run(["curl", "--proto", "=https", "-fsSL", "--retry", "4", "--max-time", "180",
                    "-o", Path(sys.argv[2]) / name, f"{base}/{name}"], check=True)
print(LIBC)
PY
)
docker build --build-arg SNAPSHOT="$snapshot" --build-arg GLIBC="$libc" \
    --iidfile "$work/image" -f .github/release-env/Dockerfile "$work/context"

# The BOM rejects any embedding of the checkout path. A generic /source would
# also match legitimate relative names such as src/commands/physical/source.rs.
# Bubblewrap needs unshare and mount inside a fresh user namespace. Drop all
# outer capabilities and use a non-root user, no network and no Docker socket.
docker run --rm --network none --read-only --user "$(id -u):$(id -g)" \
    --cap-drop ALL --security-opt no-new-privileges \
    --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
    --mount "type=bind,src=$work/source,dst=/xumi-release-checkout,readonly" \
    --mount "type=bind,src=$work/glibc,dst=/glibc,readonly" \
    --mount "type=bind,src=$rust,dst=/opt/rust,readonly" \
    --mount "type=bind,src=$work/cargo,dst=/cargo" \
    --mount "type=bind,src=$work/tmp,dst=/tmp" \
    -e PATH=/opt/rust/bin:/usr/bin:/bin -e HOME=/tmp/home -e RUSTUP_HOME=/opt/rust \
    -e CARGO_HOME=/cargo -e CARGO_NET_OFFLINE=true -e PYTHONDONTWRITEBYTECODE=1 \
    -w /xumi-release-checkout "$(cat "$work/image")" \
    python3 -B -m experiments.alpha build "$rev" /tmp/release --glibc /glibc

mkdir -- "$out"
mv "$work/tmp/release/"* "$out/"
