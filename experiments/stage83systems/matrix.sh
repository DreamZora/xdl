#!/bin/sh
# Optional parallel schedule for stage77matrix. Run inside the clean candidate clone.
set -eu
dist=$(realpath -e "$1")
# Refuse an in-progress package before starting the costly rebuild in parallel.
for input in kit/xdl trial.tar.gz xdl-linux-x86_64.tar.gz report.json; do
    if ! test -s "$dist/$input"; then
        echo "incomplete delivery: missing or empty $dist/$input" >&2
        exit 2
    fi
done
if ! test -x "$dist/kit/xdl"; then
    echo "installed compiler is not executable: $dist/kit/xdl" >&2
    exit 2
fi
mkdir "$2"
base=$(realpath -e "$2")
rev=$(git rev-parse HEAD)
for name in rc-src installed; do
    git clone --local --no-hardlinks --quiet --no-checkout . "$base/$name"
    git -C "$base/$name" checkout --quiet --detach "$rev"
    test -z "$(git -C "$base/$name" status --porcelain)"
done
(
    cd "$base/rc-src"
    export CARGO_TARGET_DIR="$base/rc-cache"
    sh experiments/stage51/rebuild.sh > "$base/rc.log" 2>&1
    work=$(head -1 "$base/rc.log")
    cmp "$work/xdl-linux-x86_64.tar.gz" "$dist/trial.tar.gz"
) &
source_pid=$!
(
    cd "$base/installed"
    unset CARGO_TARGET_DIR
    mkdir -p target/release
    cp "$dist/kit/xdl" target/release/xdl
    python3 -m experiments.stage34 --compiler "$dist/kit/xdl" --jobs 6 > "$base/installed.log" 2>&1
    cmp "$dist/kit/xdl" target/release/xdl
    test -z "$(git status --porcelain)"
) &
installed_pid=$!
(
    cd "$base/rc-src"
    # This cache starts empty. Only stage51's subsequent test executions count.
    export CARGO_TARGET_DIR="$base/rc-cache/aliases"
    for pair in local_types:local-types word_ops:word-ops full_product:product named_data:data \
                static_generate:generate pure_functions:functions native_interfaces:interfaces \
                native_system:native reset_budget:reset-budgets; do
        cargo test --no-run --locked -j 2 --no-default-features --test "${pair%:*}" \
            --features "experimental-${pair#*:}" > "$base/prepare-${pair#*:}.log" 2>&1
    done
) &
aliases_pid=$!
failed=0
for pid in "$source_pid" "$installed_pid" "$aliases_pid"; do
    wait "$pid" || failed=1
done
test "$failed" = 0
python3 -m experiments.stage77matrix --repo "$base/rc-src" --cache "$base/rc-cache" \
    --log "$base/rc.log" --installed-log "$base/installed.log" --dist "$dist" > "$base/results.json"
echo "Verified $rev. Report in $base/results.json"
