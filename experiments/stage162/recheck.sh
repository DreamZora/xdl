#!/usr/bin/env bash
# Only this host-side client sees jq and the checkout. The compiler sees a
# read-only user workspace; each preview is adopted only in a private copy.
set -euo pipefail
bin=$(realpath -- "${1:?usage: recheck.sh PATH/TO/xumi [interpreter|orc]}")
engine=${2:-interpreter}
src=experiments/stage162
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
work=$tmp/work
mkdir "$work"
cp "$src"/{*.xum,*.jsonl,xumi.toml} "$work/"
box=(bwrap --die-with-parent --unshare-all --clearenv --ro-bind "$bin" /xumi
     --ro-bind "$work" /work --chdir /work)
while read -r lib; do
    box+=(--ro-bind "$lib" "$lib")
done < <(ldd "$bin" 2>/dev/null | awk '/=> \//{print $3} /^[[:space:]]*\//{print $1}')
run() { "${box[@]}" /xumi "$@"; }
edit() { run editor edit --project xumi.toml "$@"; }
reject() {
    local code=0
    edit "$1" >"$tmp/out" 2>"$tmp/error" || code=$?
    [[ $code == 2 && ! -s $tmp/out ]] && grep -q "$2" "$tmp/error" ||
        { cat "$tmp/out" "$tmp/error" >&2; exit 1; }
}
original() {
    for file in panel.xum monitor.xum capture.xum xumi.toml; do
        cmp "$work/$file" "$src/$file"
    done
}
request() {
    jq -cn --arg sim "$1.jsonl" --arg engine "$engine" '{
        version:1,$engine,top:"/work/panel.xum",libs:["/work/capture.xum","/work/monitor.xum"],
        emit:["sv","v","rtlil","gates"],sim:$sim
    }'
}
# Keep exactly what is externally visible, not cache hit statistics.
observe() {
    run --session-v1 | jq -ce --arg engine "$engine" '
        if .ok and (.trace[-1].checked==4) and (.trace[-1].engine==$engine) and
           (.artifacts|keys)==["gates","rtlil","sv","v"]
        then {trace,artifacts} else error(.diagnostic|tostring) end'
}
adopt() {
    local report=$1 file
    shift
    for file in "$@"; do
        jq -ej --arg key "/work/$file" '.overlays[$key]' "$report" >"$work/$file"
    done
}

request start >"$tmp/base"
observe <"$tmp/base" >"$tmp/start"
{ request local; request shared; } | { run --session-v1 || test "$?" = 1; } | jq -es '
    map([.diagnostic.code,.diagnostic.event.index,.diagnostic.event.signal]) ==
    [["E_MISMATCH",2,"right"],["E_MISMATCH",2,"left"]]' >/dev/null

base=$(edit | jq -er '.snapshot')
for mode in local shared; do
    files=(panel.xum)
    jq --arg baseline "$base" '. + {$baseline}' "$src/$mode.json" >"$work/plan.json"
    if [[ $mode == shared ]]; then
        files+=(capture.xum)
        jq '.edits[0].bindings={"panel.first":"clear_b","panel.other":"clear_a"}' \
           "$work/plan.json" >"$work/wrong.json"
        reject wrong.json E_WIRING
    fi
    edit plan.json >"$tmp/edit"
    original
    jq -e --arg base "$base" --argjson count "${#files[@]}" '
        .baseline==$base and .snapshot!=$base and .diff.changed and
        .diff.old.metrics.register_bits==2 and .diff.new.metrics.register_bits==2 and
        .diff.new.outputs.left.latency==1 and .diff.new.outputs.right.latency==1 and
        (.overlays|length)==$count' "$tmp/edit" >/dev/null

    # Review and edit snapshots serve different purposes. Only the complete
    # draft crosses into the review request; its plan has its own baseline.
    if [[ $mode == shared ]]; then
        jq .wiring "$src/shared.json" >"$work/wiring.json"
        printf '%s\n' '{"tests":[{"name":"lanes","sim":"shared.jsonl"}],"limits":{"register_bits":2},"wiring":"wiring.json"}' >"$work/review.json"
        req='{"version":1,"top":"/work/xumi.toml","review":{"plan":"review.json","path":"left"}}'
        pin=$(run --session-v1 <<<"$req" | jq -er '.snapshot')
        jq -c --arg pin "$pin" --slurpfile draft "$tmp/edit" \
            '.review.baseline=$pin | .review.full=true | .overlays=$draft[0].overlays' <<<"$req" |
            run --session-v1 | jq -e '.ok and .review.wiring.checked==2 and
                .review.selection.scope=="full" and .review.tests.lanes.checked==4' >/dev/null
    fi

    # In one process compare base -> unsaved edit -> discarded edit.
    request "$mode" >"$tmp/candidate"
    {
        cat "$tmp/base"
        jq -c --slurpfile draft "$tmp/edit" '. + {overlays:$draft[0].overlays}' "$tmp/candidate"
        cat "$tmp/base"
    } | observe >"$tmp/session"

    adopt "$tmp/edit" "${files[@]}"
    cmp "$work/monitor.xum" "$src/monitor.xum"
    if [[ $mode == local ]]; then cmp "$work/capture.xum" "$src/capture.xum"; fi
    grep -q '// right' "$work/panel.xum"
    grep -q '// retain source location' "$work/capture.xum"
    observe <"$tmp/candidate" >"$tmp/cold"
    cat "$tmp/start" "$tmp/cold" "$tmp/start" | cmp - "$tmp/session"
    reject plan.json E_STALE

    jq '.undo' "$tmp/edit" >"$work/undo.json"
    edit undo.json >"$tmp/undo"
    jq -e --arg base "$base" '.snapshot==$base' "$tmp/undo" >/dev/null
    adopt "$tmp/undo" "${files[@]}"
    original
    observe <"$tmp/base" | cmp - "$tmp/start"
    echo "$mode: four samples, 2 register bits, cold and overlay outputs match; stale plan rejected and undo restored original"
done

# An interleaved module and two different parameter types. Merely comparing
# parameter spellings would miss both mistakes below.
cp -R "$src/typed" "$work/typed"
typed() { run editor edit --project typed/xumi.toml "$@"; }
base=$(typed | jq -er '.snapshot')
jq --arg baseline "$base" '. + {$baseline}' "$work/typed/update.json" >"$work/plan.json"
for pair in "0 false" "1 0"; do
    read -r index value <<<"$pair"
    jq --argjson i "$index" --arg val "$value" '.edits[$i].value=$val' "$work/plan.json" >"$work/wrong.json"
    status=0
    typed wrong.json >"$tmp/out" 2>"$tmp/error" || status=$?
    [[ $status == 2 && ! -s $tmp/out ]] && grep -q E_PARAM "$tmp/error" || exit 1
done
typed plan.json >"$tmp/edit"
jq -e '
    .diff.old.outputs.flagged.depth==0 and .diff.new.outputs.flagged.depth==2 and
    [.diff.changes[]|select(.kind=="parameter")|.new.value]==["true","3"] and
    .notices[0].code=="N_UNVERIFIED_PARAMS" and .notices[0].parameters=={N:3,INVERT:true} and
    (.overlays["/work/typed/input_gate.xum"]|contains("}\n    let qualified = sensed & take\n    drive q = qualified"))
' "$tmp/edit" >/dev/null
jq -cn --arg engine "$engine" --slurpfile draft "$tmp/edit" '
    {version:1,$engine,params:{COUNT:0,FLIP:false},top:"/work/typed/qualifier.xum",
     libs:["/work/typed/input_gate.xum"],sim:"typed/start.jsonl",emit:["sv","v","rtlil","gates"]}
    | ., (. + {sim:"typed/updated.jsonl",overlays:$draft[0].overlays}), .
' | observe | jq -es 'length==3 and .[0]==.[2] and .[0]!=.[1]' >/dev/null
echo "typed: true/3 after false/0, 2 rejected type swaps, four input combinations; $engine"

# A UTF-16 editor opens the same project using only the native LSP.
export LC_ALL=C
coproc SERVER { run editor lsp --project xumi.toml; }
pid=$SERVER_PID
exec {reader}<&"${SERVER[0]}" {writer}>&"${SERVER[1]}"
send() {
    local body=$1
    printf 'Content-Length: %s\r\n\r\n%s' "${#body}" "$body" >&"$writer"
}
receive() {
    local header line size
    IFS= read -r -t 15 -u "$reader" header
    [[ $header == 'Content-Length: '*$'\r' ]]
    size=${header#*: }
    IFS= read -r -t 15 -u "$reader" line
    [[ $line == $'\r' ]]
    IFS= read -r -t 15 -u "$reader" -N "${size%$'\r'}" packet
    jq -e "$1" >/dev/null <<<"$packet" || { echo "unexpected reply: $packet" >&2; exit 1; }
}
send '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"capabilities":{"workspace":{"workspaceEdit":{"documentChanges":true,"failureHandling":"textOnlyTransactional"}}}}}'
receive '.result.capabilities.experimental.xumiHardwareDiff.edit=="xumi/hardwareEdit"'
send '{"jsonrpc":"2.0","method":"initialized","params":{}}'
for name in panel capture; do
    send "$(jq -cn --arg uri "file:///work/$name.xum" --rawfile text "$work/$name.xum" \
        '{jsonrpc:"2.0",method:"textDocument/didOpen",params:{textDocument:{$uri,$text,version:1}}}')"
    receive '.params.diagnostics==[]'
    if [[ $name == capture ]]; then receive '.params.diagnostics==[]'; fi
done
send '{"jsonrpc":"2.0","id":2,"method":"xumi/hardwareBaseline","params":{"textDocument":{"uri":"file:///work/panel.xum","version":1}}}'
receive '.id==2 and (.result.versions|length)==2'
pin=$(jq -er '.result.baseline' <<<"$packet")
msg=$(jq -cn --arg baseline "$pin" --slurpfile plan "$src/shared.json" \
    '{jsonrpc:"2.0",id:3,method:"xumi/hardwareEdit",params:{
        textDocument:{uri:"file:///work/panel.xum",version:1},$baseline,plan:$plan[0]}}')
send "$msg"
receive '.result.wiring.checked==2 and (.result.documentChanges|length)==2 and
         all(.result.documentChanges[];.textDocument.version==1)'
send "$(jq -cn --rawfile body "$work/capture.xum" \
    '{jsonrpc:"2.0",method:"textDocument/didChange",params:{
        textDocument:{uri:"file:///work/capture.xum",version:2},contentChanges:[{text:($body+"// draft\n")}]}}')"
receive '.params.diagnostics==[]'
receive '.params.diagnostics==[]'
send "$msg"
receive '.error.code==-32801 and (.result==null)'
send '{"jsonrpc":"2.0","id":4,"method":"shutdown"}'
receive '.id==4 and .result==null'
send '{"jsonrpc":"2.0","method":"exit"}'
wait "$pid"
original
echo 'LSP: two versioned documents; changing only the unselected buffer invalidates the whole preview'
