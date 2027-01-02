#!/usr/bin/env bash
# Compile two copies of the candidate; restore only the old search in A/R.
set -euo pipefail
case "${2:-queue}" in
    queue) base=7719ed931b453e9d2beccb9a683c404fd8a7df31e9726f6f5baa3cd39e61e807 ;;
    workspace) base=a11470cfad45f0865d86461130346f4b20b014429b4d3a60191d437d80aaae5e ;;
    locality) base=b7b966bcffbf00d312807939f002079ffbf3a8f4f9e88bece605287024b74e36 ;;
    *) echo "Unknown routing comparison: $2" >&2; exit 2 ;;
esac
revision=$(git rev-parse HEAD)
git merge-base --is-ancestor "$base" "$revision"
root=${1:?new build directory}
mkdir "$root"
for role in baseline candidate; do
    dir=$root/$role
    mkdir "$dir"
    git archive "$revision" Cargo.toml Cargo.lock LICENSE build.rs src examples \
        tests/fabric_router_probe.rs | tar -x -C "$dir"
    search=$revision
    if [[ $role == baseline ]]; then
        search=$base
        git show "$base:src/fabric/pnr/search.rs" > "$dir/src/fabric/pnr/search.rs"
    fi
    (
        cd "$dir"
        cargo build --locked --release --target-dir target --bin xumi
        cargo test --locked --release --target-dir target --no-run --test fabric_router_probe \
            --message-format=json-render-diagnostics > artifacts.jsonl
        probe=$(jq -ers '
            [.[] | select(.reason == "compiler-artifact" and .target.name == "fabric_router_probe")
              | .executable | select(. != null)]
            | if length == 1 then .[0] else error("expected one routing probe") end
        ' artifacts.jsonl)
        cp "$probe" target/release/route-probe
        printf '%s\n' "$revision" "$search" > revision
    )
done
