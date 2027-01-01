#!/usr/bin/env bash
# Build third-party tools on the runner. No compiler/EDA installation is published.
set -euo pipefail
family=$1
prefix=$2
root=$PWD
work=$(mktemp -d "$RUNNER_TEMP/fpga-build.XXXXXXXX")
jobs=$(nproc)
# GitHub-hosted Ubuntu runners have at most four logical CPUs for this job.
if ((jobs > 4)); then jobs=4; fi
mkdir -p "$prefix/bin"
printf '%s\n' "$family" > "$prefix/sources"

fetch() {
    local repo=$1 revision=$2 dir="$work/$1"
    git init --quiet --object-format=sha1 "$dir"
    git -C "$dir" fetch --quiet --no-tags --depth=1 "https://github.com/YosysHQ/$repo.git" "$revision"
    git -C "$dir" checkout --quiet --detach FETCH_HEAD
    test "$(git -C "$dir" rev-parse HEAD)" = "$revision"
    printf 'https://github.com/YosysHQ/%s/tree/%s\n' "$repo" "$revision" >> "$prefix/sources"
}

configure=(-G Ninja -DCMAKE_BUILD_TYPE=MinSizeRel -DCMAKE_POLICY_VERSION_MINIMUM=3.5
           "-DCMAKE_INSTALL_PREFIX=$prefix")
pnr=(-S "$work/nextpnr" -B "$work/router" -DUSE_IPO=OFF -DBUILD_PYTHON=OFF -DEXTERNAL_CHIPDB=ON)
case $family in
    ice40)
        rev=9715a1d56580d0652b4a90d58eb4096ba537e3ce
        fetch nextpnr "$rev"
        fetch icestorm 3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7
        git -C "$work/nextpnr" apply --unidiff-zero "$root/extensions/ice40/product/nextpnr/up5k.patch"
        python3 -B - "$work" <<'PY'
from pathlib import Path
import sys
from extensions.ice40.product.nextpnr import library

work = Path(sys.argv[1])
library.emit(work / "icestorm", work / "nextpnr/ice40/up5k_dsp.inc")
PY
        cmake "${configure[@]}" "${pnr[@]}" -DARCH=ice40 '-DICE40_DEVICES=1k;5k;8k' \
            "-DCURRENT_GIT_VERSION=nextpnr-0.9-$rev+xumi-up5k" \
            -DEXTERNAL_CHIPDB_ROOT=/usr/share/nextpnr -DICESTORM_INSTALL_PREFIX=/usr \
            -DICEBOX_DATADIR=/usr/share/fpga-icestorm/chipdb
        cmake --build "$work/router" --target nextpnr-ice40 -j "$jobs"
        install "$work/router/nextpnr-ice40" "$prefix/bin/"
        ;;
    gatemate)
        rev=4f840b1d7d5fddc0f15aebb8126e65423e70dfd6
        pepper=c9fbd13c7d671a41285d2cc176842a601611ea3e
        fetch nextpnr "$rev"
        fetch prjpeppercorn "$pepper"
        fetch prjpeppercorn-test-cases d803f0b5b5578d0452d0db894e43ee31fb01ffa0
        cp "$work"/prjpeppercorn-test-cases/{cpesim.v,COPYING} "$prefix/"
        cmake "${configure[@]}" -S "$work/prjpeppercorn/libgm" -B "$work/pack" \
            "-DCURRENT_GIT_VERSION=$pepper" -DSTATIC_BUILD=OFF
        cmake --build "$work/pack" --target install -j "$jobs"
        cmake "${configure[@]}" "${pnr[@]}" -DARCH=himbaechel -DHIMBAECHEL_UARCH=gatemate \
            -DHIMBAECHEL_GATEMATE_DEVICES=CCGM1A1 "-DCURRENT_GIT_VERSION=$rev" \
            "-DHIMBAECHEL_PEPPERCORN_PATH=$work/prjpeppercorn"
        cmake --build "$work/router" --target install -j "$jobs"
        ;;
    *) echo "Unknown target family: $family" >&2; exit 2 ;;
esac
