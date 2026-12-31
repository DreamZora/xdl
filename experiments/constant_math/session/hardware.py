"""Check the live V1 artifacts on disk, including map invalidation after each edit."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage13.hardware import logic
from experiments.stage74 import encoded
from experiments.stage78lang.replay import call, require
from experiments.stage87counter.__main__ import child
from experiments.stage92.mask.replay import FORMATS, simulate
from experiments.stage100.applications.__main__ import check_files, cli

HERE = Path(__file__).resolve().parent


def hardware(work, artifacts, mask, tag):
    expected = [f"{data & mask:02x}{tag}" for data in range(256)]
    (work / "bench.v").write_text(r"""module bench;
    reg [7:0] data;
    wire [31:0] answer;
    top dut(.data(data), .\tagged (answer));
    integer i;
    initial for(i = 0; i < 256; i = i + 1) begin
        data = i;
        #1 $display("%h", answer);
    end
endmodule
""")
    costs = {}
    for fmt, reader in FORMATS.items():
        source = "dut." + fmt
        (work / source).write_text(artifacts[fmt])
        call(work, "yosys", "-qp", f"{reader} {source}; hierarchy -check -top top; proc; "
             "check -assert; select -assert-none t:$div t:$divfloor t:$mod t:$modfloor; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; "
             "check -assert; write_verilog -noattr mapped.v; write_json mapped.json")
        costs[fmt] = logic(json.loads((work / "mapped.json").read_text())["modules"]["top"])
        require(not any(costs[fmt].values()), (fmt, costs[fmt]))
        for path in (source if fmt in ("sv", "v") else "raw.v", "mapped.v"):
            lines = simulate(work, path, "top")
            for i, (got, want) in enumerate(zip(lines, expected, strict=True)):
                require(got == want, (fmt, path, i, got, want))
    return costs


def replay(exe, work):
    leaf = work / "tag.xum"
    original = None
    states = [(13, "tag.xum", 3, "030302"), (13, "named/tag.xum", 3, "030506"),
              (29, "named/tag.xum", 7, "04090a"), (29, "tag.xum", 7, "040404"),
              (13, "tag.xum", 3, "030302")]
    with child(".", exe, 0) as proc:
        for i, (n, version, mask, tag) in enumerate(states):
            leaf.write_bytes((HERE / version).read_bytes())
            req = dict(version=1, top=str(HERE / "top.xum"), libs=[str(leaf)],
                       params=dict(N=n), library_roots=["stdlib"], emit=[*FORMATS, "netmap"])
            cmd = cli(exe, req)
            if i:
                stale = call(".", *cmd, "--verify-map", work / "netmap", fails=True)
                require("E_STALE_MAP" in stale, stale)
            proc.stdin.write(encoded(req))
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            require(reply["ok"], reply.get("diagnostic"))
            artifacts = reply["artifacts"]
            check_files(work, cmd, artifacts)
            if i == 0:
                original = artifacts
            if i == len(states) - 1:
                require(artifacts == original, "changed on restore")
            else:
                print(n, version, hardware(work, artifacts, mask, tag))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    with TemporaryDirectory() as tmp:
        replay(parser.parse_args().compiler.resolve(strict=True), Path(tmp))
