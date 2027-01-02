#!/usr/bin/env bash
# Run the normal user PNL flow in separate offline directories, one case
# per invocation. A rejected edit must not consume the remaining controls.
set -euo pipefail
umask 077
: "${ARCHIVE:?private archive root}"
: "${TD:?TD 2026.2_SP1}"
: "${LICENSE_DIR:?license directory}"
plans=${1:?prepared control directory}
out=${2:?new output directory}
group=${3:?control group}
case "$group" in
    train|remote|chain|breaks|taps|ingress|arcs|storage|omissions|pins|enable) ;;
    *) exit 2 ;;
esac
mkdir "$out/$group"
exec 9>>"$ARCHIVE/.td-session.lock"
flock -x 9
status=0
for item in "$plans/data/$group"/*; do
    label=${item##*/}
    test -s "$item/$label.pnl"
    test -s "$item/$label.adc"
    taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode --mode encode \
        --td-root "$TD" --license-dir "$LICENSE_DIR" \
        --inputs "$item" --out "$out/$group/$label" || status=1
done
exit "$status"
