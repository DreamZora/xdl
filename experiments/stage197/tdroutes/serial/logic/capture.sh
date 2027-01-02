#!/usr/bin/env bash
set -euo pipefail
umask 077
: "${ARCHIVE:?local archive}"
: "${TD:?TD path}"
: "${LICENSE_DIR:?license directory}"
plans=${1:?plans}
out=${2:?new output}
mkdir "$out"
exec 9>>"$ARCHIVE/.td-session.lock"
flock -x 9
status=0
for dir in "$plans/data"/*; do
    name=${dir##*/}
    test -s "$dir/$name.pnl"
    taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode --mode encode \
        --td-root "$TD" --license-dir "$LICENSE_DIR" \
        --inputs "$dir" --out "$out/$name" || status=1
done
exit "$status"
