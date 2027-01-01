#!/usr/bin/env bash
# Ephemeral Actions host; the two independent extractions are not uploaded.
set -euo pipefail
xumi=$(realpath -e "${1:?release xumi}")
data=$(realpath -e "${2:?device data root}")
out=$(realpath -m "${3:?new output directory}")
mkdir "$out"
bash experiments/stage187/gm/package.sh "$data" --sampled | tee "$out/sampled.json"
tmp=$(mktemp -d "$RUNNER_TEMP/gm-ug1002.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
url=https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2027-01-01/oss-cad-suite-linux-x64-20270101.tgz
digest=43b51c4a3a869937f5fa8bdd8af77dba66bc448e7a20453ab0a32724e6b452f5
curl --fail --location --retry 3 -sS "$url" -o "$tmp/official.tgz"
test "$(stat -c %s "$tmp/official.tgz")" = 683378009
printf '%s  %s\n' "$digest" "$tmp/official.tgz" | sha256sum -c -
printf '%s  %s\n' "$digest" "$url" > "$out/release.txt"
for arm in A R; do
    mkdir "$tmp/$arm"
    tar -xzf "$tmp/official.tgz" -C "$tmp/$arm"
    (
        cd "$tmp/$arm/oss-cad-suite"
        set +u
        source ./environment > "$out/$arm.setup" 2>&1
        set -u
        for tool in yosys nextpnr-himbaechel gmpack; do
            test "$(command -v "$tool")" -ef "$PWD/bin/$tool"
        done
        yosys -V
        nextpnr-himbaechel --version
    ) > "$out/$arm.versions" 2>&1
done
cmp "$out/A.versions" "$out/R.versions"

mkdir "$tmp/build"
git archive HEAD Cargo.toml Cargo.lock LICENSE build.rs src examples | tar -x -C "$tmp/build"
cp experiments/stage197/quality/probe.rs "$tmp/build/examples/gm_quality.rs"
(cd "$tmp/build"; cargo build --release --locked --target-dir target --example gm_quality)
python3 -B -m experiments.stage197.quality "$xumi" "$data" "$tmp" "$out"
