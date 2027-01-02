#!/usr/bin/env bash
# CI-only API witness. The extracted Xumi kits do not need these build inputs.
set -euo pipefail
: "${DATA_ROOT:?missing prepared device data}"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cargo build --release --locked --lib --message-format=json-render-diagnostics > "$work/artifacts"
# Ask Cargo for the actual release dependencies, not the newest cached file.
deps=()
for crate in xumi serde serde_json; do
    path=$(jq -ers --arg name "$crate" '
        [.[] | select(.reason == "compiler-artifact" and .target.name == $name)
          | .filenames[] | select(endswith(".rlib"))]
        | if length == 1 then .[0] else error("expected one rlib for " + $name) end
    ' "$work/artifacts")
    deps+=(--extern "$crate=$path")
done
rustc --edition=2021 -C lto=thin -C opt-level=2 -L "dependency=$(dirname "$path")" \
    "${deps[@]}" experiments/stage189/coverage/bound.rs -o "$work/bound"
"$work/bound" "$DATA_ROOT/ccgm1a1-fbga324" "${1:?native output}" \
    "${2:?coverage report}" "${3:?new report}" "$(git rev-parse HEAD)" "${@:4}"
