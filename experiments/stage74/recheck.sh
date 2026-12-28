#!/bin/sh
# Run the same contract against an unpacked candidate. Use an empty work root.
set -eu
if [ "$#" -ne 5 ]; then
  echo 'usage: sh experiments/stage74/recheck.sh BASE BASE_PROBE CANDIDATE CANDIDATE_PROBE NEW_WORK' >&2
  exit 2
fi
: "${XDL_LIBERTY:?set XDL_LIBERTY to the fixed SG13G2 three-corner library directory}"
base=$1
probe=$2
candidate=$3
other=$4
work=$5
mkdir "$work"
run_support() {
    python3 -m experiments.stage74systems --compiler "$2" --full >"$work/$1-full.json"
    python3 -m experiments.stage74probe.verify --compiler "$2" --probe "$3" >"$work/$1-probe.json"
    python3 -m experiments.stage67area --compiler "$2" --liberty "$XDL_LIBERTY" \
        --out "$work/area-$1"
}
run_support base "$base" "$probe"
run_support test "$candidate" "$other"
python3 -m experiments.stage74.fallback --compiler "$base" --candidate "$candidate" \
    --cpu "${MAP_CPU:-7}" --out "$work/fallback.json"
python3 -m experiments.stage74 --compiler "$base" --probe "$probe" \
    --candidate "$candidate" --candidate-probe "$other" \
    --cpu "${REPLAY_CPUS:-11,12,13,14}" --out "$work/runs"
python3 -m experiments.stage74.support --work "$work" --out "$work/runs"
python3 -m experiments.stage74 --check "$work/runs" --compiler "$base" --candidate "$candidate"
for label in paired repeat; do
    second=$candidate
    if [ "$label" = repeat ]; then second=$base; fi
    python3 -m experiments.stage74edits --compiler "$base" --candidate "$second" \
        --cpu "${EDIT_CPU:-9}" --out "$work/$label"
    python3 -m experiments.stage74edits --check "$work/$label"
done
