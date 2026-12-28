#!/bin/sh
# Run from a disposable full checkout. All build products stay under target.
set -eu
if [ -e target/release/xdl ] || [ -L target/release/xdl ]; then
  echo 'Use a fresh checkout without target/release/xdl' >&2
  exit 1
fi
mkdir -p target
d=$(mktemp -d "$PWD/target/check-XXXXXXXX")
echo "$d"
revision=$(git rev-parse --verify HEAD)
echo "$revision" > "$d/revision"
# A supplied Cargo cache must use one subdirectory per feature set.
cache=${CARGO_TARGET_DIR:-"$d"}
case "$cache" in /*) ;; *) cache="$PWD/$cache" ;; esac
exe="$cache/default/release/xdl"
if [ -f tests/full_product.rs ]; then profile=--release; else profile=''; fi
export XDL_STORAGE_MCU="$d/mcu.json" XDL_STORAGE_DIR="$d/inputs"
python3 -m experiments.stage8b.mcu --export "$XDL_STORAGE_MCU"
python3 -m experiments.stage8b.storage --export "$XDL_STORAGE_DIR"
cargo fmt --all -- --check
profiles="default legacy forward word combined jit"
parallel=${XDL_MATRIX_JOBS:-1}
case "$parallel" in 1|2|3|6) ;; *) echo "XDL_MATRIX_JOBS must be 1, 2, 3 or 6" >&2; exit 2 ;; esac
run_profile() (
  n=$1
  export CARGO_TARGET_DIR="$cache/$n"
  case "$n" in
    default) set -- ;;
    forward) set -- --features experimental-ram-forwarding ;;
    word) set -- --features experimental-rtlil-forwarding ;;
    legacy) set -- --no-default-features ;;
    jit) set -- --features llvm-orc ;;
    combined) set -- --features llvm-orc,experimental-ram-forwarding,experimental-rtlil-forwarding ;;
  esac
  cargo build --release --locked -j 6 --bin xdl "$@"
  cargo test -j 6 --locked $profile --all-targets --no-fail-fast "$@" > "$d/$n-tests.log" 2>&1
  cargo clippy -j 6 --locked --all-targets "$@" -- -D warnings > "$d/$n-clippy.log" 2>&1
  cargo test --locked --release "$@" --test hierarchy_perf --test expansion_limits --test sim_expansion --test timing_preflight --test timing_scale --test storage_mcu --test storage_vectors -- --ignored --test-threads=1 > "$d/$n-more.log" 2>&1
  (cd "$cache" && sha256sum "$n/release/xdl") > "$d/$n.sha256"
)
# Each profile writes only to its own target and log paths. Always join every
# launched process before reporting an error, including on serial runs.
pids=""
count=0
failed=0
for n in $profiles; do
  run_profile "$n" > "$d/$n-build.log" 2>&1 &
  pids="$pids $!"
  count=$((count+1))
  if [ "$count" = "$parallel" ]; then
    for pid in $pids; do wait "$pid" || failed=1; done
    pids=""
    count=0
  fi
done
if [ "$failed" = 1 ]; then
  echo "Failed build, test or Clippy. See per-profile logs under $d" >&2
  exit 1
fi
for n in $profiles; do cat "$d/$n.sha256"; done > "$d/SHA256SUMS"

export CARGO_TARGET_DIR="$cache/aliases"
run_alias() {
  cargo test --locked --test "$1" --no-default-features --features "experimental-$2" > "$d/alias-$2.log" 2>&1
  grep -Eq '^test result: ok\. [1-9][0-9]* passed; 0 failed; 0 ignored;' "$d/alias-$2.log"
}
run_alias local_types local-types
run_alias word_ops word-ops
if [ -f tests/full_product.rs ]; then
  run_alias full_product product
fi
if [ -f tests/native_system.rs ]; then
  run_alias named_data data
  run_alias static_generate generate
  run_alias pure_functions functions
  run_alias native_interfaces interfaces
  run_alias native_system native
fi
if [ -f tests/reset_budget.rs ]; then
  run_alias reset_budget reset-budgets
fi
unset CARGO_TARGET_DIR
mkdir -p target/release
cp "$exe" target/release/xdl
export XDL_COMPILER="$exe" XDL="$exe" XDL_EDITOR_COMPILER="$exe"
python3 -m experiments.stage5 --compiler "$exe" --json "$d/5.json"
python3 -m experiments.stage5.check_extra --compiler "$exe"
python3 -m experiments.stage34 --compiler "$exe" --jobs 6 > "$d/tests.log"
cp "$(head -1 "$d/tests.log")/results.json" "$d/results.json"
if [ -f tests/full_product.rs ]; then
  python3 -m xdl_tools catalog check --std
  python3 -m experiments.stage51.snippets --compiler "$exe" --jit "$cache/jit/release/xdl"
  python3 -m experiments.stage18 --revision "$revision" --out "$d/xdl-linux-x86_64.tar.gz" > "$d/receipt.json"
  python3 -m experiments.stage51 --compiler "$exe" --jit "$cache/jit/release/xdl" \
      --revision "$revision" --receipt "$d/receipt.json" --json "$d/view.json" \
      --kit "$d/xdl-linux-x86_64.tar.gz" --compare
fi
for n in $profiles; do
  awk -v n="$n" '/^test result: ok/ {s+=$4; i+=$8}
    END {printf "%-10s %d passed, %d ignored\n",n,s,i; if (!s || i!=10) exit 1}' "$d/$n-tests.log"
  awk '/^test result: ok/ {s+=$4; i+=$8}
    END {printf "  extra    %d passed, %d ignored\n",s,i; if (s!=10 || i) exit 1}' "$d/$n-more.log"
done
echo "Verified $d"
