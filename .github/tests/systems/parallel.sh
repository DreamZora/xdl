#!/usr/bin/env bash
# Run independent host judges. A failed check must not cancel the other engine.
set -euo pipefail
x="${RUNNER_TEMP:?}/default/kit/xumi"
jit="$RUNNER_TEMP/static-orc/kit/xumi"
out="$RUNNER_TEMP/evidence"
pids=()
names=()

start() {
    local name=$1
    shift
    echo "Starting $name"
    names+=("$name")
    "$@" &
    pids+=("$!")
}

# Keep incomplete stdout apart from reports if the child exits unsuccessfully.
report() {
    local file=$1
    shift
    "$@" > "$RUNNER_TEMP/$file"
    if [[ $file == *.jsonl ]]; then
        jq -es 'map(.case) == ["blink","feedback","bus","stream"]' "$RUNNER_TEMP/$file" > /dev/null
    else
        jq -e . "$RUNNER_TEMP/$file" > /dev/null
    fi
    mv "$RUNNER_TEMP/$file" "$out/$file"
}

case "$1" in
    projects)
        for suite in 176 176.probes 179.frame 179.writeback; do
            start "$suite" report "$suite.json" python3 -B -m "experiments.stage$suite" "$x" --jit "$jit"
        done
        start 177-default python3 -B -m experiments.stage177 --compiler "$x" --out "$out/177-default.json"
        start 177-static python3 -B -m experiments.stage177 --compiler "$jit" --out "$out/177-static.json"
        start 180 python3 -B -m experiments.stage180 --compiler "$x" --jit "$jit" --out "$out/180"
        start 178-default report 178-default.jsonl timeout 10m bash experiments/stage178/check.sh "$x" interpreter
        start 178-static report 178-static.jsonl timeout 10m bash experiments/stage178/check.sh "$jit" orc
        ;;
    systems)
        start 182-default python3 -B -m experiments.stage182.systems "$x" --out "$out/182-default.json"
        start 182-static python3 -B -m experiments.stage182.systems "$jit" --orc --out "$out/182-static.json"
        ;;
    *) echo "unknown group: $1" >&2; exit 2 ;;
esac

status=0
for i in "${!pids[@]}"; do
    code=0
    wait "${pids[$i]}" || code=$?
    if (( code != 0 )); then
        echo "::error::${names[$i]} failed with status $code"
        status=1
    fi
    printf '%s\t%s\n' "${names[$i]}" "$code" >> "$out/$1.tsv"
done
exit "$status"
