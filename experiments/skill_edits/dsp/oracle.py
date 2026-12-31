"""Independent integer model and structural checks for the stereo mixer."""
import itertools
import json
import random
import subprocess

DEFAULT = (8, 6, 4)
CONFIGS = (DEFAULT, (2, 1, 0), (5, 7, 6), (11, 4, 0), (41, 24, 22))
DESIGN = ["stereo.xum", "--lib", "mix_lane.xum"]


def stimuli(w, g, f):
    n, c = 1 << (w - 1), 1 << (g - 1)
    yield 1, 0, 1, -n, -n, -c, -c
    xs = sorted({-n, -1, 0, 1, n - 1})
    ks = sorted({-c, -1, 0, min(1, c - 1), c - 1})
    for pair in itertools.product(xs, xs, ks, ks):
        yield 0, 1, 1, *pair
    # Opposite signs and near cancellation retain the fractional residue.
    for k in (min(1 << f, c - 1), c - 1, -c):
        yield 0, 1, 1, n - 1, 1 - n, k, k - 1 if k > -c else k + 1
    rng = random.Random((w << 16) | (g << 8) | f)
    for i in range(192):
        yield (int(i in (21, 96, 143)), int(i % 5 != 1), int(i % 7 != 3),
               rng.randrange(-n, n), rng.randrange(-n, n),
               rng.randrange(-c, c), rng.randrange(-c, c))


def vectors(w, g, f):
    n = 1 << (w - 1)

    def sample(total):
        scaled = total // (1 << f)
        return max(-n, min(n - 1, scaled)) % (1 << w)

    state = None
    for rst, advance, fresh, left, right, a, b in stimuli(w, g, f):
        row = dict(inputs=dict(rst=rst, advance=advance, fresh=fresh,
                               left=left % (1 << w), right=right % (1 << w),
                               a=a % (1 << g), b=b % (1 << g)))
        yl = sample(left * a + right * b)
        yr = sample(right * a + left * b)
        lanes = {"stereo.l.y": yl, "stereo.r.y": yr}
        if state is not None:
            row["before"] = state | lanes
        if rst:
            state = dict(valid=0, yl=0, yr=0)
        elif advance:
            if fresh:
                state = dict(valid=1, yl=yl, yr=yr)
            else:
                state = dict(state, valid=0)
        yield dict(row, expect=state | lanes)


def check_ports(sig, dims, inputs, outputs):
    for kind, wanted in (("inputs", inputs), ("outputs", outputs)):
        actual = {k: v["type"] for k, v in sig[kind].items()}
        if actual != wanted:
            raise ValueError(f"{sig['module']} {kind}: expected {wanted}, got {actual}")
    if sig["parameter_types"] != dict(W="pos", G="pos", F="nat") or sig["parameters"] != dims:
        raise ValueError(f"{sig['module']}: expected W/G/F {dims}, got {sig['parameters']}")


def check_design(ir, w, g, f):
    defs = ir.get("definitions", {})
    if ir.get("top") != "stereo" or "stereo" not in defs:
        raise ValueError("missing stereo")
    top = defs["stereo"]
    dims = dict(W=w, G=g, F=f)
    x, k = f"sint[{w}]", f"sint[{g}]"
    check_ports(top["signature"], dims,
                dict(clk="clock", rst="bit", advance="bit", fresh="bit",
                     left=x, right=x, a=k, b=k),
                dict(valid="bit", yl=x, yr=x))
    for name, direct, other in (("l", "left", "right"), ("r", "right", "left")):
        inst = top.get("instances", {}).get(name, {})
        lane = defs.get(inst.get("definition"), {})
        if lane.get("module") != "mix_lane" or lane["domains"]:
            raise ValueError(f"expected combinational mix_lane at stereo.{name}")
        check_ports(lane["signature"], dims,
                    dict(x=x, gain=k, cross_x=x, cross_gain=k), dict(y=x))
        for port, source in dict(x=direct, gain="a", cross_x=other, cross_gain="b").items():
            node = top["nodes"][inst["inputs"][port]]
            if node["op"] != "ref" or node["signal"] != source:
                raise ValueError(f"stereo.{name}.{port} must connect directly to {source}")


def score(exe, task, work, *, orc=False, hardware=False):
    if task != "edit":
        raise ValueError(task)

    def run(args, *, data=None, invalid=False):
        result = subprocess.run([exe, *args], cwd=work, input=data,
                                capture_output=True, text=True, timeout=60)
        if invalid:
            if not result.returncode or "E_CONSTRAINT" not in result.stderr:
                raise ValueError(f"expected constraint rejection: {args}")
        elif result.returncode:
            raise ValueError(result.stderr.strip() or f"failed: {args}")
        return result.stdout

    engines = ["interpreter", "orc"] if orc else ["interpreter"]
    results = []
    for w, g, f in CONFIGS:
        params = [] if (w, g, f) == DEFAULT else ["-P", f"W={w}", "-P", f"G={g}", "-P", f"F={f}"]
        args = [*DESIGN, *params]
        rows = list(vectors(w, g, f))
        data = "".join(json.dumps(row) + "\n" for row in rows)
        for engine in engines:
            reply = run([*args, "--sim", "-", "--engine", engine,
                         "--probe", "stereo.l.y", "--probe", "stereo.r.y"], data=data)
            summary = json.loads(reply.splitlines()[-1])
            if (summary["engine"] != engine or summary["status"] != "ok"
                    or summary["checked"] != len(rows) or summary["samples"] != len(rows)):
                raise ValueError(f"{engine} incomplete: {summary}")
        check_design(json.loads(run([*args, "--emit", "ir"])), w, g, f)
        report = json.loads(run(["diff", "stereo.xum", *args, "--json"]))
        metrics = report["new"]["metrics"]
        if metrics["register_bits"] != 2 * w + 1 or any(metrics[k] for k in (
                "latch_bits", "ram_bits", "read_register_bits", "reset_release_bits", "synchronizer_bits")):
            raise ValueError(f"W={w} G={g} F={f}: unexpected state {metrics}")
        results.append(dict(W=w, G=g, F=f, samples=len(rows), register_bits=metrics["register_bits"]))

    leaf = json.loads(run(["mix_lane.xum", "--emit", "signature"]))
    if leaf["parameters"] != dict(W=8, G=6, F=4):
        raise ValueError(f"mix_lane: changed defaults {leaf['parameters']}")
    for source in (DESIGN, ["mix_lane.xum"]):
        for override in ("W=1", "F=6"):
            run([*source, "-P", override, "--emit", "signature"], invalid=True)
    return dict(engines=engines, configs=results, invalid=4)
