"""Known-answer edit sequences for RC2's two multi-file system designs."""
from itertools import islice
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from ..stage74edits import FORMAL, sha, wire
from ..stage74systems import _materialize, _project

RC2 = "d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168"
SYSTEMS = {"r6c": ("PipeCore32", 54, 4), "n4b": ("IrqCore32", 60, 6)}
STEPS = ("check", "sources", "repeat", "leaf", "leaf_back", "port", "port_back",
         "image", "image_back", "error", "repair")
CACHE = ("rebuilt", "reused", "timing_rebound", "plan_reused")
OUTPUTS = ["source-graph", "signature", "sv", "v"]


def schedule(rounds):
    yield 0, "initial", "hot"
    for i in range(1, rounds + 1):
        for j, step in enumerate(STEPS):
            for mode in (("fresh", "hot") if (i + j) % 2 else ("hot", "fresh")):
                yield i, step, mode


def expected(samples, step):
    """First instruction is LUI x8, 2. Apply only the specified differences."""
    def phase(pins):
        if pins is None:
            return None
        out = pins.copy()
        if step == "port":
            out["commit_word"] = out["insn"]
        if step == "image":
            for key in ("local_rsp_data", "m0_rdata", "insn"):
                if out[key] == 0x2437:
                    out[key] = 0x3437
        if out["retire"]:
            out["rd_data"] = {"leaf": 0x2001, "image": 0x3000}.get(step, 0x2000)
        return out

    rows = [dict(sample=i, before=phase(pre), after=phase(post))
            for i, (_, post, pre) in enumerate(samples, 1)]
    return rows + [dict(status="ok", samples=6, checked=6, engine="interpreter")]


class Design:
    def __init__(self, name):
        core, line, cycle = SYSTEMS[name]
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.args, stream = _materialize(name, base)
            self.req = dict(version=1, **_project(Path("."), self.args))
            self.files = {p.name: p.read_bytes() for p in base.iterdir()
                          if p.suffix in (".xdl", ".hex")}
            samples = list(islice(stream, 6))
        self.top = self.req["top"]
        self.name = Path(self.top).stem
        self.core = core
        self.line = line
        self.defs = {Path(f).stem for f in [self.top, *self.req["libs"]]}
        require(len(samples) == 6 and
                [(i, y["insn"], y["rd"], y["rd_data"]) for i, (_, y, _) in enumerate(samples, 1)
                 if y["retire"]] == [(cycle, 0x2437, 8, 8192)], "LUI precondition")
        self.ports = set(samples[0][1])
        self.edits = {}
        self.payloads = {}
        self.traces = {}

        def change(key, path, old, new):
            original = self.files[path]
            require(original.count(old) == 1, f"lost edit site {path}")
            self.edits[key] = path, original.replace(old, new)
            self.edits["repair" if key == "error" else key + "_back"] = path, original

        change("leaf", "Imm32.xdl", b"55) ? u :", b"55) ? (u | 1) :")
        change("error", "Imm32.xdl", b"opcode == 55", b"invalid == 55")
        change("port", self.top, b"out insn: uint[32],", b"out insn: uint[32], out commit_word: uint[32],")
        self.edits["port"] = self.top, self.edits["port"][1].replace(
            b"drive insn = cpu.insn", b"drive insn = cpu.insn\n        drive commit_word = cpu.insn")
        change("image", "code.hex", b"00002437\n", b"00003437\n")
        for step in ("initial", *STEPS):
            request = self.req.copy()
            if step == "sources":
                request["emit"] = ["source-graph"]
            elif step != "check":
                variant = step if step in ("leaf", "port", "image") else "base"
                trace = expected(samples, variant)
                file = variant + ".jsonl"
                self.files[file] = b"".join(
                    wire(dict(inputs=x, expect=row["after"], **(
                        {"before": row["before"]} if row["before"] is not None else {})))
                    for (x, _, _), row in zip(samples, trace[:-1], strict=True))
                self.traces[step] = wire(trace)
                request["sim"] = file
            self.payloads[step] = wire(request)

    def manifest(self):
        return dict(files={k: sha(v) for k, v in self.files.items()},
                    edits={k: [p, sha(v)] for k, (p, v) in self.edits.items()},
                    requests={s: sha(p) for s, p in self.payloads.items()})

    def validate(self, raw, step, mode, artifacts=False):
        reply = json.loads(raw)
        require(raw.endswith(b"\n") and reply["version"] == 1, "bad frame")
        if step == "error":
            d = reply["diagnostic"]
            require(reply["ok"] is False and d["code"] == "E_NAME" and "invalid" in d["message"]
                    and d["instance"] == self.name + ".cpu.imm" and d["params"] == {}
                    and d["primary"] == dict(file="Imm32.xdl", line=19, column=35, end_column=42)
                    and d["secondary"] == dict(file=self.core + ".xdl", line=self.line,
                                               column=14, end_column=17), "wrong location")
            return reply
        require(reply["ok"] is True, f"{step}: {reply.get('diagnostic')}")
        require(reply["top"] == self.name, "wrong top")
        if step in self.traces:
            require(wire(reply["trace"]) == self.traces[step], f"stale {step} trace")
        else:
            require("trace" not in reply, "unexpected simulation")
        if mode == "fresh" or step == "initial":
            built = self.defs
        elif step.startswith("leaf"):
            built = {"Imm32", self.core, self.name}
        elif step.startswith("port"):
            built = {self.name}
        elif step.startswith("image"):
            built = {"BootRom", self.name}
        else:
            built = set()
        for field, want in (("rebuilt", built), ("reused", self.defs - built)):
            observed = [item.split("$")[0] for item in reply[field]]
            require(len(observed) == len(want) and set(observed) == want,
                    f"{step} {field} mismatch {observed}")
        require(reply["timing_rebound"] is bool(built) and
                reply["plan_reused"] is (not built and step in self.traces), "wrong reuse flags")
        outputs = reply["artifacts"]
        require(set(outputs) == (set(OUTPUTS) if artifacts else
                                 {"source-graph"} if step == "sources" else set()), "wrong outputs")
        if "source-graph" in outputs:
            sources = self.files.copy()
            if step in self.edits:
                path, content = self.edits[step]
                sources[path] = content
            graph = outputs["source-graph"]["files"]
            require(len(graph) == len(self.defs) and
                    {s["path"]: s["sha256"] for s in graph} ==
                    {p: sha(v) for p, v in sources.items() if p.endswith(".xdl")}, "stale sources")
        if artifacts:
            ports = outputs["signature"]["outputs"]
            require(set(ports) == self.ports | ({"commit_word"} if step == "port" else set())
                    and (step != "port" or ports["commit_word"]["width"] == 32), "wrong signature")
        return {key: value for key, value in reply.items() if key not in CACHE}
