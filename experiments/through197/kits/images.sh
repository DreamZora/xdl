#!/usr/bin/env bash
# Convert each database once, then independently decode both kits.
set -euo pipefail
export FAMILY=${1:?ice40 or gatemate} SCOPE=native XUMI_ICE_ROOT=/usr
export RUNNER_TEMP="${RUNNER_TEMP:?}/physical-$FAMILY"
export DATA_ROOT="$RUNNER_TEMP/device-data" XUMI_GM_ROOT="$RUNNER_TEMP/eda-gatemate"
root="${OUT:?}/physical/$FAMILY"
mkdir -p "$RUNNER_TEMP/evidence" "$OUT/physical"
mkdir "$root"

bash .github/targets/data.sh prepare
bash .github/targets/data.sh generate
python3 -B .github/targets/check_data.py "$FAMILY" "$DATA_ROOT" | tee "$root/devices.jsonl"
cp "$DATA_ROOT/SOURCES" "$root/data-sources.txt"
bash .github/targets/install.sh "$FAMILY"
if [[ $FAMILY == gatemate ]]; then
    bash .github/targets/data.sh reference
    cp "$RUNNER_TEMP/evidence/sources" "$root/model-sources.txt"
fi
cp "$RUNNER_TEMP"/evidence/*.tsv "$root/"

for build in default static-orc; do
    exe=$XUMI
    if [[ $build == static-orc ]]; then exe=$JIT; fi
    mkdir -p "$root/$build/evidence"
    XUMI="$exe" RUNNER_TEMP="$root/$build" bash .github/targets/native.sh
    if [[ $FAMILY == ice40 ]]; then
        python3 -B -m experiments.fabric.blink "$exe" "$DATA_ROOT" "$root/$build/blink"
    fi
done

python3 -B -m experiments.through197.kits.images "$FAMILY" "$XUMI" "$JIT" "$root"
