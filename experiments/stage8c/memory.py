"""Exercise retained read_now RAM and combinational ROM under async_sync."""
import argparse
from dataclasses import dataclass
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage7a.runner import invoke, success
from . import ROOT, bench
from .hardware import FILES, replay
from .simulation import trace


@dataclass(frozen=True)
class Case:
    kind: str
    edge: str
    active: str
    nested: bool

    @property
    def top(self):
        return "Wrapper" if self.nested else "Store"

    @property
    def name(self):
        return f"{self.top}/{self.kind}/{self.edge}/{self.active}"

    @property
    def inputs(self):
        pins = dict(clk=1, rst=1, addr=1)
        if self.kind != "rom":
            pins.update(din=8, we=1)
        if self.kind == "masked":
            pins.update(mask=8)
        return pins

    outputs = dict(q=8)

    def project(self, work, compiler):
        (work / "data.hex").write_text("03\nb4\n")
        command = [compiler, self.top + ".xum", "--image", "DATA=data.hex"]
        for module, domain in [("Store", "local"), ("Wrapper", "parent")]:
            ports = ["in clk: clock", "in rst: reset", f"in addr: uint[1] @{domain}"]
            if self.kind != "rom":
                ports += [f"in din: uint[8] @{domain}", f"in we: bit @{domain}"]
            if self.kind == "masked":
                ports.append(f"in mask: uint[8] @{domain}")
            ports.append(f"out q: uint[8] @{domain}")
            if module == "Store":
                memory = "rom" if self.kind == "rom" else "ram"
                body = [f"{memory} cells: uint[8] depth 2 init DATA",
                        "port word = read_now(cells, addr)"]
                if memory == "ram":
                    mask = ", mask" if self.kind == "masked" else ""
                    body.append(f"write cells(addr, din, we{mask})")
                body.append("drive q = word")
            else:
                args = ", ".join(f"{pin} = {pin}" for pin in self.inputs)
                body = [f"inst store = Store({args})", "drive q = store.q"]
                command += ["--lib", "Store.xum"]
            (work / f"{module}.xum").write_text(
                f"module {module}({', '.join(ports)}) {{\n"
                f"    domain {domain} = {self.edge}(clk) reset async_sync {self.active}(rst)\n"
                f"    sync {domain} {{\n" + "".join(f"        {line}\n" for line in body)
                + "    }\n}\n")
            if module == self.top:
                break
        return command

    def events(self):
        idle = int(self.edge == "falling")
        asserted = int(self.active == "high")

        def row(edge, reset, addr, expected, data=0x2a, enable=1, mask=0xff):
            pins = dict(clk=idle ^ edge, rst=asserted if reset else 1-asserted, addr=addr)
            if self.kind != "rom":
                pins.update(din=data, we=enable)
            if self.kind == "masked":
                pins.update(mask=mask)
            return pins, dict(q=expected)

        if self.kind == "rom":
            # No initial reset. Address changes must be visible even at rest.
            yield row(0, 0, 0, 3)
            yield row(1, 0, 1, 0xb4)
            yield row(1, 1, 0, 3)
            yield row(0, 1, 1, 0xb4)
            yield row(1, 0, 0, 3)
            return

        yield row(0, 1, 0, 3)
        yield row(0, 0, 0, 3)
        for _ in range(2):
            yield row(1, 0, 0, 3)
            yield row(0, 0, 0, 3)
        yield row(1, 0, 0, 0x2a)
        yield row(0, 0, 0, 0x2a, 0x5c)
        # Only reset and clock change. A late write here would expose 0x5c.
        yield row(1, 1, 0, 0x2a, 0x5c)
        yield row(1, 1, 1, 0xb4)
        yield row(0, 0, 0, 0x2a, 0x5c)
        for _ in range(2):
            yield row(1, 0, 0, 0x2a, 0x5c)
            yield row(0, 0, 0, 0x2a, 0x5c)
        final = 0x2c if self.kind == "masked" else 0x5c
        yield row(1, 0, 0, final, 0x5c, mask=0x0f)
        yield row(0, 0, 1, 0xb4, enable=0)
        yield row(1, 0, 1, 0xb4, enable=0)
        yield row(0, 0, 0, final)


def check_release(work, case, target):
    modules = json.loads((work / "raw.json").read_text())["modules"]
    chains = [(name, net["bits"]) for name, module in modules.items()
              for net in module["netnames"].values()
              if net["attributes"].get("ASYNC_REG") == "TRUE"]
    private = "xumi$local$reset"
    if case.kind == "rom":
        if chains or private in modules["Store"]["ports"]:
            raise ValueError(f"{case.name} {target}: combinational ROM has a release chain")
        return
    if len(chains) != 1 or chains[0][0] != case.top or len(chains[0][1]) != 2:
        raise ValueError(f"{case.name} {target}: expected one two-stage release chain")
    if case.nested:
        wrapper = modules["Wrapper"]
        pins = wrapper["cells"]["store"]["connections"]
        if pins[private] != chains[0][1][1:] or pins["rst"] != wrapper["ports"]["rst"]["bits"]:
            raise ValueError(f"{case.name} {target}: wrong reset binding")


def check_map(work, command, case):
    mapping = json.loads(success(invoke(work, command, "--emit", "netmap")))
    definitions = mapping["definitions"]
    write = definitions["Store"]["memories"]["cells"].get("write")
    if case.kind == "rom":
        if write is not None or any(net["role"] == "release" for unit in definitions.values()
                                    for net in unit["generated"].values()):
            raise ValueError(f"{case.name}: unexpected ROM write port or release chain")
    elif write["async_assertion"] != dict(signal="rst", active_high=case.active == "high"):
        raise ValueError(f"{case.name}: incorrect write inhibition on external reset")


def check(work, compiler, case):
    command = case.project(work, compiler)
    events = list(case.events())
    (work / "events.jsonl").write_text("".join(
        json.dumps(dict(inputs=pins, expect=expected)) + "\n" for pins, expected in events))
    for known in (False, True):
        options = ["--known-bits"] if known else []
        result = invoke(work, command, "--events", "events.jsonl", *options)
        trace(result, case, events, known, None)

    bench.prepare(work, case, events, clock="clk")
    for target, file in FILES.items():
        success(invoke(work, command, "--emit", target, "-o", file))
        replay(work, case, events, target)
        check_release(work, case, target)
    check_map(work, command, case)
    print(case.name, len(events), "events")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    for params in product(("ram", "masked", "rom"), ("rising", "falling"),
                          ("low", "high"), (False, True)):
        with TemporaryDirectory() as tmp:
            check(Path(tmp), compiler, Case(*params))


if __name__ == "__main__":
    main()
