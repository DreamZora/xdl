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
for n in default legacy forward word combined jit;do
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
  cargo test -j 6 --locked $profile --all-targets "$@" > "$d/$n-tests.log" 2>&1
  cargo clippy -j 6 --locked --all-targets "$@" -- -D warnings > "$d/$n-clippy.log" 2>&1
  cargo test --locked --release "$@" --test hierarchy_perf --test expansion_limits --test sim_expansion --test timing_preflight --test timing_scale --test storage_mcu --test storage_vectors -- --ignored --test-threads=1 > "$d/$n-more.log" 2>&1
  (cd "$cache" && sha256sum "$n/release/xdl") >> "$d/SHA256SUMS"
done
export CARGO_TARGET_DIR="$cache/aliases"
cargo test --locked --test local_types --no-default-features --features experimental-local-types
cargo test --locked --test word_ops --no-default-features --features experimental-word-ops
if [ -f tests/full_product.rs ]; then
  cargo test --locked --test full_product --no-default-features --features experimental-product
fi
if [ -f tests/native_system.rs ]; then
  cargo test --locked --test named_data --no-default-features --features experimental-data
  cargo test --locked --test static_generate --no-default-features --features experimental-generate
  cargo test --locked --test pure_functions --no-default-features --features experimental-functions
  cargo test --locked --test native_interfaces --no-default-features --features experimental-interfaces
  cargo test --locked --test native_system --no-default-features --features experimental-native
fi
unset CARGO_TARGET_DIR
mkdir -p target/release
cp "$exe" target/release/xdl
export XDL_COMPILER="$exe" XDL="$exe" XDL_EDITOR_COMPILER="$exe"
python3 -m experiments.stage5 --compiler "$exe" --json "$d/5.json"
python3 -m experiments.stage5.check_extra --compiler "$exe"
python3 -m experiments.stage34 --jobs 6 > "$d/tests.log"
cp "$(head -1 "$d/tests.log")/results.json" "$d/results.json"
if [ -f tests/full_product.rs ]; then
  python3 -m xdl_tools catalog check --std
  python3 -m experiments.stage51.snippets --compiler "$exe" --jit "$cache/jit/release/xdl"
  python3 -m experiments.stage18 --revision "$revision" --out "$d/xdl-linux-x86_64.tar.gz" > "$d/receipt.json"
  python3 -m experiments.stage51 --compiler "$exe" --jit "$cache/jit/release/xdl" \
      --revision "$revision" --receipt "$d/receipt.json" --json "$d/view.json" \
      --kit "$d/xdl-linux-x86_64.tar.gz" --compare
fi
for n in default legacy forward word combined jit; do
  awk -v n="$n" '/^test result: ok/ {s+=$4; i+=$8}
    END {printf "%-10s %d passed, %d ignored\n",n,s,i; if (!s || i!=10) exit 1}' "$d/$n-tests.log"
  awk '/^test result: ok/ {s+=$4; i+=$8}
    END {printf "  extra    %d passed, %d ignored\n",s,i; if (s!=10 || i) exit 1}' "$d/$n-more.log"
done
echo "Verified $d"
