#!/usr/bin/env bash
# After .github/targets/data.sh prepare + generate for FAMILY=gatemate.
set -euo pipefail
root=$(realpath "${1:?data root}")
name=ccgm1a1-fbga324
dest=$name-tree
shift
if [[ ${1:-} == --sampled ]]; then dest=$name-tree-sampled; fi
test ! -e "$root/$dest"
work=$(mktemp -d "$RUNNER_TEMP/tree-pack.XXXXXXXX")
mkdir "$work/src" "$work/output"
git archive HEAD experiments/stage187/gm/pack.py experiments/fabric/gm/{layout,switches}.py |
    tar -x -C "$work/src"
python=$(readlink -f /usr/bin/python3)
bwrap --die-with-parent --unshare-all --clearenv --tmpfs /tmp --dev /dev \
    --ro-bind "$python" "$python" --ro-bind /usr/lib /usr/lib \
    --symlink usr/lib /lib --ro-bind /lib64 /lib64 \
    --ro-bind "$work/src" /convert --chdir /convert --bind "$work/output" /devices \
    --ro-bind "$RUNNER_TEMP/database" /peppercorn --ro-bind "$root/$name" /base \
    --setenv PYTHONHASHSEED 0 --setenv PYTHONUTF8 1 \
    "$python" -B -S -m experiments.stage187.gm.pack --database /peppercorn \
    --base /base --out "/devices/$dest" "$@"
mv -T "$work/output/$dest" "$root/$dest"
