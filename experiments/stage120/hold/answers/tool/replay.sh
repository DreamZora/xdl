#!/bin/bash
set -eu
d=$(dirname "$0")
python3 -m xdl_tools rtl_ip "$d/$1peak.xdl" --rtl "$d/peak.v" --module peak -P W=6 --sim "$d/public.jsonl" --compiler target/engineering/base
