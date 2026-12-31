#!/usr/bin/env bash
# The host plays an editor client. Inside bubblewrap: only xumi, its dynamic
# runtime and a private copy of the user inputs, without the source tree.
set -euo pipefail
export LC_ALL=C
bin=$(realpath -- "${1:?usage: recheck.sh PATH/TO/xumi}")
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
cp experiments/stage124/ports/{*.xum,xumi.toml} "$dir/"
leaf=sample_stage.xum
original=$(cat "$dir/$leaf")
delayed=$(sed -e '/next sample/i\        reg delayed: uint[W] = 0' \
              -e '/drive q/i\        next delayed = sample' \
              -e 's/drive q = sample/drive q = delayed/' "$dir/$leaf")
sandbox=(bwrap --die-with-parent --unshare-all --clearenv --ro-bind "$bin" /xumi
         --bind "$dir" /work --chdir /work)
while read -r lib; do
    sandbox+=(--ro-bind "$lib" "$lib")
done < <(ldd "$bin" 2>/dev/null | awk '/=> \//{print $3} /^[[:space:]]*\//{print $1}')
run() { "${sandbox[@]}" /xumi "$@"; }

# Preview and --check do not touch the source. An invalid design cannot
# overwrite the file. A repaired source must round-trip to the initial layout.
sed -i 's/drive q = sample/drive q=sample/' "$dir/$leaf"
[[ $(run editor fmt "$leaf") == "$original" ]]
code=0
run editor fmt --check "$leaf" || code=$?
[[ $code == 1 ]]
sed -i 's/drive q=sample/drive q=ghost/' "$dir/$leaf"
code=0
failure=$(run editor fmt --write "$leaf" --project xumi.toml 2>&1) || code=$?
[[ $code == 2 && "$failure" == *E_NAME* ]]
grep -q 'drive q=ghost' "$dir/$leaf"
sed -i 's/drive q=ghost/drive q=sample/' "$dir/$leaf"
run editor fmt --write "$leaf" --project xumi.toml
run editor fmt --check "$leaf"
cmp "$dir/$leaf" "experiments/stage124/ports/$leaf"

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
uri=file:///work/$leaf
send '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"capabilities":{"workspace":{"workspaceEdit":{"documentChanges":true}},"textDocument":{"rename":{"prepareSupport":true}}}}}'
receive '.id==1 and .result.capabilities.positionEncoding=="utf-16"'
send '{"jsonrpc":"2.0","method":"initialized","params":{}}'
send "$(jq -cn --arg uri "$uri" --arg text "$original" \
    '{jsonrpc:"2.0",method:"textDocument/didOpen",params:{textDocument:{$uri,$text,version:1}}}')"
receive '.params.version==1 and .params.diagnostics==[]'
send "$(jq -cn --arg uri "$uri" '{jsonrpc:"2.0",id:2,method:"xumi/hardwareBaseline",params:{textDocument:{$uri,version:1}}}')"
receive '.id==2 and .result.root=="file:///work/readout.xum"'
pin=$(jq -er '.result.baseline' <<<"$packet")
change() {
    send "$(jq -cn --arg uri "$uri" --argjson version "$1" --arg text "$2" \
        '{jsonrpc:"2.0",method:"textDocument/didChange",params:{textDocument:{$uri,$version},contentChanges:[{$text}]}}')"
    receive ".params.version==$1 and ($3)"
}
compare() {
    send "$(jq -cn --arg uri "$uri" --argjson version "$1" --arg baseline "$pin" \
        '{jsonrpc:"2.0",id:3,method:"xumi/hardwareDiff",params:{textDocument:{$uri,$version},$baseline}}')"
    receive ".id==3 and ($2)"
}
clean='.params.diagnostics==[]'
change 2 "$delayed" "$clean"
compare 1 '.error.code==-32801'
compare 2 '.result.diff | .old.metrics.register_bits==14 and .new.metrics.register_bits==28 and
    .new.outputs.left.latency==2 and .new.outputs.busy.latency==0 and
    ([.changes[]|select(.kind=="register")|.path]|sort)==["readout.a.delayed","readout.b.delayed"]'
change 3 "${delayed/= din/= ghost}" '.params.diagnostics[0] | .code=="E_NAME" and .data.instance=="readout.a"'
compare 3 '.result.status=="invalid" and (.result|has("diff")|not)'
change 4 "$delayed" "$clean"
compare 4 '.result.status=="ok" and .result.diff.new.metrics.register_bits==28'
change 5 "$original" "$clean"
compare 5 '.result.diff.changed==false'

# A new local constant appears only in this buffer. Preview, but do not apply.
named=$(sed -e '/sync rising/i\    const ZERO = 0' -e 's/] = 0/] = ZERO/' "$dir/$leaf")
change 6 "$named" "$clean"
navigate() {
    send "$(jq -cn --arg method "textDocument/$1" --arg uri "$uri" \
        '{jsonrpc:"2.0",id:4,$method,params:{textDocument:{$uri,version:6},position:{line:1,character:10},context:{includeDeclaration:true},newName:"INIT"}}')"
    receive ".id==4 and ($2)"
}
navigate definition '.result.range.start=={"line":1,"character":10}'
navigate references '(.result|length)==2'
navigate prepareRename '.result.placeholder=="ZERO"'
navigate rename '.result.documentChanges[0] | .textDocument.version==6 and (.edits|length)==2'
send '{"jsonrpc":"2.0","id":5,"method":"shutdown"}'
receive '.id==5 and .result==null'
send '{"jsonrpc":"2.0","method":"exit"}'
wait "$pid"
cmp "$dir/$leaf" "experiments/stage124/ports/$leaf"

# Independent edge expectations: q is the current sample or the previous one.
replay() {
    printf '%s\n' '{"inputs":{"rst":1,"din":9},"expect":{"q":0}}' \
        "{\"inputs\":{\"rst\":0,\"din\":47},\"expect\":{\"q\":$1}}" \
        "{\"inputs\":{\"rst\":0,\"din\":29},\"expect\":{\"q\":$2}}" |
        run "$leaf" -P W=7 --sim - | jq -es 'last | .status=="ok" and .checked==3' >/dev/null
}
replay 47 29
printf '%s\n' "$delayed" > "$dir/$leaf"
replay 0 47
echo 'editor: fmt/check/write, LSP 14 -> 28 -> invalid -> 28 -> 14 bits, rename preview and both traces passed'
