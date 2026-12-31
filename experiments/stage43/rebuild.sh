#!/bin/sh
# Run from a disposable full checkout with the pinned tool paths in the environment.
set -eu
if [ -e target/release/xumi ] || [ -L target/release/xumi ]; then echo "Use a fresh checkout" >&2; exit 1; fi
: "${XUMI_LIBERTY:?set the path to the three SG13G2 libraries}"
: "${XUMI_45_BASE:?set the directory containing the frozen plain compiler}"
mkdir -p target
d=$(mktemp -d "$PWD/target/check-XXXXXXXX")
echo "$d"
git rev-parse HEAD > "$d/revision"
exe="$d/default/release/xumi"
rtl="$d/forward/release/xumi"
word="$d/word/release/xumi"
export XUMI_STORAGE_MCU="$d/mcu.json" XUMI_STORAGE_DIR="$d/inputs"
python3 -m experiments.stage8b.mcu --export "$XUMI_STORAGE_MCU"
python3 -m experiments.stage8b.storage --export "$XUMI_STORAGE_DIR"
cargo fmt --all -- --check
for n in default legacy forward word combined jit;do
  export CARGO_TARGET_DIR="$d/$n"
  case "$n" in
    default) set -- ;;
    forward) set -- --features experimental-ram-forwarding ;;
    word) set -- --features experimental-rtlil-forwarding ;;
    legacy) set -- --no-default-features ;;
    jit) set -- --features llvm-orc ;;
    combined) set -- --features llvm-orc,experimental-ram-forwarding,experimental-rtlil-forwarding ;;
  esac
  cargo build --release --locked -j 6 --bin xumi "$@"
  cargo test -j 6 --locked --all-targets "$@" > "$d/$n-tests.log" 2>&1
  cargo clippy -j 6 --locked --all-targets "$@" -- -D warnings > "$d/$n-clippy.log" 2>&1
  cargo test --locked --release "$@" --test hierarchy_perf --test expansion_limits --test sim_expansion --test timing_preflight --test timing_scale --test storage_mcu --test storage_vectors -- --ignored --test-threads=1 > "$d/$n-more.log" 2>&1
  sha256sum "$CARGO_TARGET_DIR/release/xumi" >> "$d/compilers.txt"
done
unset CARGO_TARGET_DIR
cargo test --locked --test local_types --no-default-features --features experimental-local-types
python3 -m experiments.stage5 --compiler "$exe" --json "$d/5.json"
python3 -m experiments.stage5.check_extra --compiler "$exe"
mkdir -p target/release
cp "$exe" target/release/xumi
export XUMI_COMPILER="$exe" XUMI="$exe" XUMI_EDITOR_COMPILER="$exe"
python3 -m experiments.stage34 --jobs 6 > "$d/tests.log"
cp "$(head -1 "$d/tests.log")/results.json" "$d/results.json"
python3 -m experiments.stage41a --compiler "$exe" --liberty "$XUMI_LIBERTY" --jobs 6 --compare
python3 -m experiments.stage42paths --compiler "$exe" --rtl "$rtl" --word "$word" --out "$d/targets" --jobs 4 --compare-rebuild
python3 -m experiments.stage42paths.placement "$d/targets" --compare
python3 -m experiments.stage42b.measure --out "$d/selection" --verify-only --evidence "$d/targets/results.json" --default "$exe" --forward "$rtl" --word "$word"
python3 -m experiments.stage42four --baseline "$exe" --candidate "$word" --out "$d/four" --compare
for n in default word forward combined; do
  extra=''
  case "$n" in word|combined) extra=--rtlil-forwarding ;; esac
  python3 -m experiments.stage8b.hardware --compiler "$d/$n/release/xumi" --jobs 4 --json "$d/$n-storage.json" $extra
done
python3 -m experiments.stage36c --compiler "$exe" --jobs 4 > "$d/36c.log"
python3 -m experiments.stage39a --baseline "$exe" --candidate "$word" --jobs 4 --reference "$(tail -1 "$d/36c.log")" > "$d/39a.log"
python3 -m experiments.stage39c --compiler "$exe" --word "$word" --jobs 4 --rtl "$rtl" > "$d/39c.log"
python3 -m experiments.stage40a --compiler "$exe" --liberty "$XUMI_LIBERTY" --jobs 3 > "$d/40a.log"
python3 -m experiments.stage40b --compiler "$exe" --jobs 4 --compare > "$d/40b.log"
python3 -m experiments.stage40b.proof "$(head -1 "$d/40b.log")" --compare
python3 -m experiments.stage40.verify "$d" --stage36c "$(head -1 "$d/36c.log")" --stage39a "$(head -1 "$d/39a.log")" --stage39c "$(head -1 "$d/39c.log")" --stage40a "$(head -1 "$d/40a.log")" --stage40b "$(head -1 "$d/40b.log")" > "$d/merge.json"
python3 -m experiments.stage39hold --baseline "$exe" --rtl "$rtl" --word "$word" --out "$d/held" --compare
python3 -m experiments.stage41proof.hardware --compiler "$exe" --jobs 3 --compare > "$d/proof.log"
python3 -m experiments.stage41proof "$(head -1 "$d/proof.log")" --compiler "$exe" --compare
python3 -m experiments.stage41bind --compiler "$exe" --compare
python3 -m experiments.stage41bind.hardware --compiler "$exe" --compare
python3 -m experiments.stage45ai --base "$XUMI_45_BASE" --candidate "$exe" --jobs 3 --compare
echo "Verified $d"
