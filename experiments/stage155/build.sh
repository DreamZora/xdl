#!/bin/sh
# A package manager supplies two independently locked snapshots and a fresh path.
set -eu
xdl=${1:?expected the xdl executable}
old=${2:?expected the previous package root}
new=${3:?expected the candidate package root}
install=${4:?expected a new installation directory}
requirements=$(dirname "$0")/project.toml
for root in "$old" "$new"; do
    reply=$("$xdl" compat check "$requirements" --project "$root/xdl.toml")
    printf '%s\n' "$reply" | jq -e '
        .format == "xdl-compat-v1" and .status == "compatible" and
        (.selected | .project == 1 and .project_lock == 1 and
                     .session == 1 and .diagnostic == 1)' >/dev/null
done
reply=$("$xdl" compat migrate "$old" "$new" xdl.toml --out "$install")
printf '%s\n' "$reply" | jq -e '.status == "migrated"' >/dev/null
exec "$xdl" project "$install/active/xdl.toml" --locked --emit sv
