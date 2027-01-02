#!/usr/bin/env bash
# Reuse the exact replayed images and their input projects in the 195 job.
set -euo pipefail
root=${1:?replayed system deliveries}
out=${2:?new evidence directory}
mkdir "$out"
python3 -B -m experiments.stage189.coverage.gm_systems "${DATA_ROOT:?prepared device data}" "$root" "$out/coverage.json"
bash experiments/stage189/coverage/check-bound.sh "$root" "$out/coverage.json" "$out/bound.json" --systems
python3 -B -m experiments.stage189.coverage.sta "$root" "$out/coverage.json" "$out/sta.json" --systems
