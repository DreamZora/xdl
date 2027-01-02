#!/usr/bin/env bash
# Read and encode ordinary user PNL files independently, with no physical devices.
set -euo pipefail
umask 077
: "${ARCHIVE:?private root}"
: "${TD:?tool directory}"
: "${LICENSE_DIR:?license directory}"
inputs=${1:?directory of prepared inputs}
out=${2:?new output directory}
mkdir "$out"
exec 9>>"$ARCHIVE/.td-session.lock"
flock -x 9
status=0
for item in "$inputs"/data/*; do
    name=${item##*/}
    test -s "$item/$name.pnl"
    test -s "$item/$name.adc"
    taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode --mode encode \
        --td-root "$TD" --license-dir "$LICENSE_DIR" --inputs "$item" --out "$out/$name" || status=1
done
exit "$status"
