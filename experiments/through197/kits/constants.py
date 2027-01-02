"""Check high fanout beyond the exhaustive solver's placement-pair limit."""
import json

from experiments.stage175.native.verify import require
from .models import check_bundle, invoke

WIDTH = 520


def diagram(value, shared=False):
    pads = [f"p{i}" for i in range(WIDTH)]
    sites = [
        '{name="left",mode="tie",x=0,y=100,resources=["left"],claims={sources=1},pins={p="left"}}',
        '{name="right",mode="tie",x=0,y=0,resources=["right"],claims={sources=1},'
        'pins={p="right"},writes=[{bit=527,value=false}]}',
    ]
    switches = []
    for i, pad in enumerate(pads):
        source = "left" if shared or i % 2 == 0 else "right"
        # For the split version each sink is closer to the *wrong* source.
        y = 100 if shared or i % 2 else 0
        sites.append(f'{{name="{pad}",mode="put",pad="{pad}",x=1,y={y},'
                     f'resources=["{pad}"],pins={{p="{pad}"}}}}')
        switches.append(f'{{name="to{i}",from="{source}",to="{pad}",'
                        f'writes=[{{bit={i},value=true}}]}}')
    names = json.dumps(["left", "right", *pads])
    return f'''schema=2
part="islands"
package="fanout"
revision="1"
requires=["fixed","routing","pools"]
bits=528
ones=[527]
recipe={{order="lsb",crc="ccitt_false",frames=[{{source=[0,66]}}]}}
wires={names}
resources={names}
pools={{sources=2}}
sites=[{",".join(sites)}]
switches=[{",".join(switches)}]
[modes]
tie={{role="fixed",inputs=[],output="p",truth="{value}"}}
put={{role="output",input="p"}}
'''.encode()


def constant_exits(exe):
    pins = dict(part="islands", package="fanout", pins={f"q[{i}]":f"p{i}" for i in range(WIDTH)})
    cases = []
    for value in (0, 1):
        design = (f"module ties(out q: uint[{WIDTH}]) {{ drive q = "
                  f"{value * ((1 << WIDTH) - 1)} }}").encode()

        def deliver(part, board=pins, error=None):
            inputs = {"data/device.toml": part, "pins.json": json.dumps(board).encode(),
                      "ties.xum": design}
            return invoke(exe, inputs, "implement", "ties.xum", "--device-data", "data",
                          "--pins", "pins.json", "--seed", "1", "--out", "out", error=error)

        def verify(part, shared):
            report, files = deliver(part)
            check_bundle(report, files, json.dumps(pins).encode())
            image = files["image.bit"]
            require(image == b"\xff"*65 + bytes([128 if shared else 0]), image.hex())
            require(("-reachable-constants" in report["mapping"]) != shared, report["mapping"])
            cells = json.loads(files["circuit.json"])["cells"]
            layout = json.loads(files["layout.json"])
            bound = {report["device_bindings"]["sites"][i]["name"]:cell
                     for i,cell in zip(layout["sites"], cells, strict=True)}
            require(len(cells) == len(bound) == WIDTH + (1 if shared else 2), len(cells))
            for root in (["left"] if shared else ["left", "right"]):
                source = bound[root]
                require(source["kind"] == f"truth:{value}" and not source["inputs"], source)
                wire = source["outputs"]["O"]
                loads = range(WIDTH) if shared else range(int(root == "right"), WIDTH, 2)
                require(len(layout["routes"][str(wire)]) == len(loads), root)
                for i in loads:
                    port = bound[f"p{i}"]
                    require(port["name"] == f"q[{i}]" and port["inputs"] == {"I":wire}, i)
            return files

        part = diagram(value)
        first = verify(part, False)
        deliver(part, dict(pins, disabled_switches=["to519"]), error="E_IMPLEMENT")
        deliver(part.replace(b"sources=2", b"sources=1"), error="E_IMPLEMENT")
        verify(diagram(value, True), True)
        require(verify(part, False) == first, "unstable restoration")
        cases.append(dict(value=value, loads=WIDTH, split=2, shared=1, restored=True))
    return cases
