#!/usr/bin/env bash
# Prepare device data separately from the EDA cross-check. Never expose a design
# to a converter. The staged inputs, but not the checkout, are mounted below.
set -euo pipefail
case "$FAMILY" in
    ice40) converter=ice ;;
    gatemate) converter=gm ;;
    *) echo "Unknown family: $FAMILY" >&2; exit 2 ;;
esac
revision=$(git rev-parse "HEAD:experiments/fabric/$converter")
database=$RUNNER_TEMP/database
ice='0~20250207git7fbf8c0+dfsg1-1build1'
pepper=c9fbd13c7d671a41285d2cc176842a601611ea3e
models=d803f0b5b5578d0452d0db894e43ee31fb01ffa0

fetch() {
    local dir="$RUNNER_TEMP/$1"
    git init --quiet --object-format=sha1 "$dir"
    git -C "$dir" fetch --quiet --no-tags --depth=1 "https://github.com/YosysHQ/$1.git" "$2"
    test "$(git -C "$dir" rev-parse FETCH_HEAD)" = "$2"
}

case "$1" in
    prepare)
        sudo apt-get update -q
        packages=(bubblewrap jq)
        if [[ $FAMILY == ice40 ]]; then
            packages+=("fpga-icestorm-chipdb=$ice")
        fi
        sudo apt-get install -y --no-install-recommends "${packages[@]}"
        dpkg-query -W "${packages[@]%%=*}" > "$RUNNER_TEMP/evidence/data-packages.tsv"
        if [[ $FAMILY == gatemate ]]; then
            fetch prjpeppercorn "$pepper"
            mkdir "$database"
            git -C "$RUNNER_TEMP/prjpeppercorn" archive "$pepper" gatemate delay COPYING | tar -x -C "$database"
        fi
        echo "converter=$revision" >> "$GITHUB_OUTPUT"
        ;;
    generate)
        src=$RUNNER_TEMP/convert
        mkdir "$src" "$DATA_ROOT"
        git archive HEAD -- "experiments/fabric/$converter/*.py" | tar -x -C "$src"
        python=$(readlink -f /usr/bin/python3)
        cmd=(bwrap --die-with-parent --unshare-all --clearenv --tmpfs /tmp --dev /dev
             --ro-bind "$python" "$python" --ro-bind /usr/lib /usr/lib
             --symlink usr/lib /lib --ro-bind /lib64 /lib64
             --ro-bind "$src" /convert --chdir /convert --bind "$DATA_ROOT" /devices
             --setenv PYTHONHASHSEED 0 --setenv PYTHONUTF8 1)
        case $FAMILY in
            ice40)
                for part in hx1k-tq144 hx8k-ct256 up5k-sg48; do
                    "${cmd[@]}" --ro-bind /usr/share/fpga-icestorm/chipdb /chipdb \
                        "$python" -B -S -m experiments.fabric.ice --chipdb /chipdb \
                        --part "$part" --out "/devices/$part"
                done
                notice=NOTICE.ice40
                cp experiments/fabric/ice/NOTICE "$DATA_ROOT/$notice"
                source="Ubuntu resolute fpga-icestorm-chipdb=$ice"
                ;;
            gatemate)
                "${cmd[@]}" --ro-bind "$database" /peppercorn \
                    "$python" -B -S -m experiments.fabric.gm --database /peppercorn \
                    --out /devices/ccgm1a1-fbga324
                notice=PEPPERCORN-LICENSE
                cp "$database/COPYING" "$DATA_ROOT/$notice"
                source="https://github.com/YosysHQ/prjpeppercorn/tree/$pepper"
                ;;
        esac
        cd "$DATA_ROOT"
        printf '%s\nConverter tree: %s\n' "$source" "$revision" > SOURCES
        sha256sum SOURCES "$notice" */device.json */switches.bin > SHA256SUMS
        ;;
    reference)
        # Keep third-party reference code and the runtime data package disjoint.
        mkdir -p "$XUMI_GM_ROOT"
        cp -r "$database"/{gatemate,delay} "$XUMI_GM_ROOT/"
        cp "$database/COPYING" "$XUMI_GM_ROOT/COPYING.peppercorn"
        if [[ $SCOPE == native ]]; then
            fetch prjpeppercorn-test-cases "$models"
            git -C "$RUNNER_TEMP/prjpeppercorn-test-cases" archive "$models" cpesim.v COPYING \
                | tar -x -C "$XUMI_GM_ROOT"
            git -C "$RUNNER_TEMP/prjpeppercorn" archive "$pepper" libgm | tar -x -C "$RUNNER_TEMP"
            cmake -G Ninja -S "$RUNNER_TEMP/libgm" -B "$RUNNER_TEMP/pack" \
                -DCMAKE_BUILD_TYPE=MinSizeRel "-DCMAKE_INSTALL_PREFIX=$XUMI_GM_ROOT" \
                "-DCURRENT_GIT_VERSION=$pepper" -DSTATIC_BUILD=OFF
            cmake --build "$RUNNER_TEMP/pack" --target install -j 3
            printf 'https://github.com/YosysHQ/prjpeppercorn-test-cases/tree/%s\n' "$models" \
                >> "$RUNNER_TEMP/evidence/sources"
        fi
        ;;
    *) echo "Unknown preparation step: $1" >&2; exit 2 ;;
esac
