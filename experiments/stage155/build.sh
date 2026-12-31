#!/bin/sh
# A package manager supplies two independently locked snapshots and a fresh path.
set -eu
xumi=${1:?expected the xumi executable}
old=${2:?expected the previous package root}
new=${3:?expected the candidate package root}
install=${4:?expected a new installation directory}
requirements=$(dirname "$0")/project.toml
for root in "$old" "$new"; do
    reply=$("$xumi" compat check "$requirements" --project "$root/xumi.toml")
    printf '%s\n' "$reply" | jq -e '
        .format == "xumi-compat-v1" and .status == "compatible" and
        (.selected | .project == 1 and .project_lock == 1 and
                     .session == 1 and .diagnostic == 1)' >/dev/null
done
reply=$("$xumi" compat migrate "$old" "$new" xumi.toml --out "$install")
printf '%s\n' "$reply" | jq -e '.status == "migrated"' >/dev/null
exec "$xumi" project "$install/active/xumi.toml" --locked --emit sv
