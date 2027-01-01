#!/usr/bin/env bash
# The stage harness isolates Xumi before checking its images on the host.
set -euo pipefail
evidence=$RUNNER_TEMP/evidence
out=$evidence/native
case "$FAMILY" in
    ice40)
        stage=175
        cases=( {hx1k,hx8k,up5k}/{counter,workload}/{1,7,41}/native )
        ;;
    gatemate)
        stage=181
        cases=( {pulse_count,masked_bank}/{1,7,41} )
        ;;
    *) echo "Unknown family: $FAMILY" >&2; exit 2 ;;
esac
/usr/bin/time -o "$evidence/native.time" -f 'wall_s=%e\npeak_kib=%M\nstatus=%x' \
    bash "experiments/stage$stage/native/check.sh" "$XUMI" "$DATA_ROOT" "$out" \
    2>&1 | tee "$evidence/native.log"
for dir in "${cases[@]}"; do
    for file in image.bit circuit.json layout.json report.json; do
        path=$out/$dir/$file
        if [[ ! -f $path || ! -s $path || -L $path ]]; then
            echo "Missing native artifact: $path" >&2
            exit 1
        fi
    done
done
python3 -B -m experiments.fabric.audit_timing "$DATA_ROOT" "$out" "$FAMILY" "$evidence/timing.json"
python3 -B -m experiments.stage189.coverage "$DATA_ROOT" "$out" "$FAMILY" "$evidence/stage189-coverage.json"
