#!/usr/bin/env bash
# Build in separate trees. Within one job only the benchmark chooses CPU affinity
# and the order of the baseline, candidate and independent baseline copy.
set -euo pipefail
out="${RUNNER_TEMP:?}/measure"
old="$RUNNER_TEMP/prior"
mkdir "$out" "$old"
printf 'suite=%s\nbaseline=%s\ncandidate=%s\nrun=%s/%s\n' \
    "$SUITE" "$BASE" "$GITHUB_SHA" "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT" > "$out/build.txt"
test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
git merge-base --is-ancestor "$BASE" HEAD
python3 -B -m experiments.evidence_guard "$BASE"
# Both probe implementations and the delay bank are part of the frozen workload.
if [[ "$SUITE" == 182-* ]]; then
    git diff --exit-code "$BASE" HEAD -- Cargo.lock examples/{profile_replay.rs,profile_replay/,engine_reuse.rs} \
        experiments/stage111/design/{history,hold_bit}.xum
fi
git archive "$BASE" | tar -xf - -C "$old"

deps=(time)
build=(--locked --release --bin xumi)
bench=()
dir=target/release
case "$SUITE" in
    174-default) ;;
    182-default) build+=(--example profile_replay) ;;
    182-static-orc)
        target=x86_64-unknown-linux-gnu
        deps+=(llvm-21-dev libzstd-dev libxml2-dev zlib1g-dev libedit-dev libffi-dev)
        build+=(--example engine_reuse --target "$target" --features llvm-orc)
        export LLVM_CONFIG=llvm-config-21
        export RUSTFLAGS="-C target-feature=+crt-static"
        dir="target/$target/release"
        bench+=(--orc)
        ;;
    *) echo "Unknown benchmark: $SUITE" >&2; exit 2 ;;
esac

rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal
sudo apt-get update -q
sudo apt-get install -y --no-install-recommends "${deps[@]}"
{
    rustc -Vv
    cargo -V
    printf 'cargo build %s\nRUSTFLAGS=%s\n' "${build[*]}" "${RUSTFLAGS:-}"
    if [[ "$SUITE" == 182-static-orc ]]; then "$LLVM_CONFIG" --version; fi
} >> "$out/build.txt"
for tree in "$old" "$GITHUB_WORKSPACE"; do
    (cd "$tree" && cargo build "${build[@]}")
    if [[ "$SUITE" == 182-static-orc ]]; then
        for binary in xumi examples/engine_reuse; do
            info=$(LC_ALL=C readelf -ld "$tree/$dir/$binary")
            if [[ "$info" == *NEEDED* || "$info" == *INTERP* ]]; then
                echo "Expected a static executable: $tree/$dir/$binary" >&2
                exit 1
            fi
        done
        printf "Static link verified: %s\n" "$tree/$dir/{xumi,examples/engine_reuse}" >> "$out/build.txt"
    fi
done

python3 -B -u -m "experiments.stage${SUITE%%-*}.bench" \
    "$old/$dir/xumi" "$GITHUB_WORKSPACE/$dir/xumi" "${bench[@]}" \
    --base-rev "$BASE" --candidate-rev "$GITHUB_SHA" --out "$out/$SUITE.json" \
    2>&1 | tee "$out/bench.log"
