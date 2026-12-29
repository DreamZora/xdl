#!/bin/sh
set -eu
exec "$1" properties "$2" --events "$3" \
    --ordered ticket receipt --cancel rst \
    --domain issue --accept push space \
    --deliver-domain claim --deliver valid take
