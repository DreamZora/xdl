#!/usr/bin/env bash
# Prepare the new device directory without access to any circuit or replay.
set -euo pipefail
xumi=${1:?xumi}
data=${2:?stage 175 data root}
out=${3:?new output directory}
mkdir "$out"
staging=$(mktemp -d)
trap 'rm -r -- "$staging"' EXIT
git archive HEAD -- 'experiments/fabric/ice/*.py' experiments/stage187/ice/pack.py | tar -x -C "$staging"
python=$(readlink -f /usr/bin/python3)
chipdb=/usr/share/fpga-icestorm/chipdb
mkdir "$out/data"
bwrap --die-with-parent --unshare-all --clearenv --tmpfs /tmp --dev /dev \
    --ro-bind "$python" "$python" --ro-bind /usr/lib /usr/lib \
    --symlink usr/lib /lib --ro-bind /lib64 /lib64 \
    --ro-bind "$staging" /convert --chdir /convert --bind "$out/data" /devices \
    --setenv PYTHONHASHSEED 0 --setenv PYTHONUTF8 1 --ro-bind "$chipdb" /chipdb \
    "$python" -B -S -m experiments.stage187.ice.pack --chipdb /chipdb --out /devices/hx8k-ct256 \
    | tee "$out/geometry.json"
cp experiments/fabric/ice/NOTICE "$out/data/NOTICE.ice40"
{ dpkg-query -W fpga-icestorm-chipdb; git rev-parse HEAD; } > "$out/data/SOURCES"
python3 -B -m experiments.stage187.ice.check "$xumi" "$data/hx8k-ct256" "$out"
