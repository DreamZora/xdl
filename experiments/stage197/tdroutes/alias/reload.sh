#!/usr/bin/env bash
# Invoke each control independently. One refusal must not skip the restoration.
set -eu
umask 077
archive=$1
base=$2
root=$3
mkdir "$root"
cases=(base south6 south2 north return both restore)
if [[ ${4:-} == turn ]]; then
    cases=(plansbase plansmid fitbase fitmid reviewbase reviewmid other track restore)
fi
flock -x "$archive/.td-session.lock" bash -eu -c '
for name in "${@:3}"; do
    src=$2/$name
    mkdir "$src"
    taskset -c 3 bwrap --die-with-parent --unshare-all --unshare-user --disable-userns --new-session --clearenv \
        --tmpfs /tmp --dev /dev --proc /proc --ro-bind /usr /usr --symlink usr/bin /bin \
        --symlink usr/lib /lib --symlink usr/lib64 /lib64 --ro-bind "$1/$name.pnl" /in/design.pnl \
        --ro-bind "$1/$name.adc" /in/design.adc --bind "$src" /work \
        /usr/bin/cp /in/design.pnl /in/design.adc /work/
    taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode --mode encode \
        --inputs "$src" --out "$2/td-$name" --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR" \
        || test -e "$2/td-$name/design/sample.json"
done
' sh "$base/inputs" "$root" "${cases[@]}"
