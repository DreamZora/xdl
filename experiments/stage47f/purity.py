"""Conservative check over trusted elaborated IR. These are experiment codes."""
from . import LANES, WIDTHS, libraries, require

BASE = {"at", "domains", "format", "instances", "latch", "module", "nodes", "parameters",
        "signals", "signature", "source", "sync_level", "variant"}
OPS = {"ref", "const", "^", "&", "slice", "bit_at", "cat", "-%", "mux"}
GRAY = "std$coding$$XBinaryToGray$W$"
ENCODE = "acme$codec$$Encode$W$"
DELAY = "std$queues$$XDelay$W$8$N$2"
HOLD = "acme$codec$$Delay$W$8"


class Rejected(ValueError):
    def __init__(self, reason, path, definition, at):
        self.info = dict(reason=reason, path=path, source=definition["source"],
                         line=at["line"], column=at["column"])
        super().__init__(str(self.info))


def combinational(definitions, root):
    """Only accept the tested data-only subset, including the entire instance tree."""
    done = set()

    def walk(key, path, stack):
        if key in done:
            return
        d = definitions[key]

        def reject(reason, obj=d):
            raise Rejected(reason, path, d, obj["at"])

        if key in stack:
            reject("recursive")
        if len(d["domains"]) > 1:
            reject("multiple domains")
        if d["latch"] or d["sync_level"]:
            reject("level-sensitive")
        if d["format"] != "xumi-ir-v1" or set(d) - BASE:
            reject("unsupported structure")
        for site, child in d.get("instances", {}).items():
            walk(child["definition"], path+"."+site, stack | {key})
            if child["controls"] or child["domain"] is not None:
                reject("instance control", child)
        for signal in d["signals"].values():
            if signal["role"] not in {"input", "output", "instance_output", "wire"}:
                reject("non-combinational signal", signal)
        if d["domains"]:
            reject("clock domain")
        for s in d["signals"].values():
            if s["domain"] is not None or s["port_role"] not in {None, "data"}:
                reject("non-data port", s)
        if any(node["op"] not in OPS for node in d["nodes"]):
            reject("unsupported operator")
        done.add(key)

    walk(root, root, set())
    return sorted(done)


def rejection(definitions, key, reason):
    try:
        combinational(definitions, key)
    except Rejected as error:
        require(error.info["reason"] == reason, error.info)
        return error.info
    raise ValueError(f"accepted {key}")


def check_graph(mode, result, paths):
    user = mode in ("user", "swap")
    defs = result.artifacts["ir"]["definitions"]
    expected = {"Twin": "Twin"}
    aliases = []
    for lane, (name, alias) in zip(("Twin.a", "Twin.b"), LANES, strict=True):
        source = name.lower()+"/"+name+".xum"
        expected[lane] = name
        history = lane+".hold"
        if user:
            aliases.append((source, alias, "acme.codec"))
            expected[history] = HOLD
            history += ".delay"
        else:
            aliases.append((source, "Q"+alias, "std.queues"))
            if mode == "std":
                aliases.append((source, alias, "std.coding"))
        expected[history] = DELAY
        if mode != "inline":
            for site, w in (("first", "8"), ("again", "8"), ("small", "5")):
                path = lane+"."+site
                if user:
                    expected[path] = ENCODE+w
                    expected[path+".leaf"] = "acme$codec$$Encoder$W$"+w
                    path += ".leaf.gray"
                expected[path] = GRAY+w
    require(paths == expected and set(paths.values()) == set(defs), "unexpected sharing")
    actual = []
    for binding in result.report["bindings"]:
        key = binding["key"]
        require(binding["path"] == libraries(mode)[key], "wrong dependency")
        if binding["source"].split("/")[0] in ("left", "right"):
            actual.append((binding["source"], binding["local"], key))
    require(sorted(actual) == sorted(aliases), actual)
    clean = {}
    if mode != "inline":
        for width in WIDTHS:
            key = (ENCODE if user else GRAY)+str(width)
            clean[key] = combinational(defs, key)
    bad = rejection(defs, HOLD if user else DELAY, "non-combinational signal")
    require(bad["source"] == "std/XDelay.xum", bad)
    state = {}
    for path, key in paths.items():
        for name, signal in defs[key]["signals"].items():
            if signal["role"] == "register":
                state[path+"."+name] = signal["width"]
    tail = ".hold.delay.stages" if user else ".hold.stages"
    require(state == {"Twin.a"+tail: 18, "Twin.b"+tail: 18}, state)
    return dict(definitions=len(defs), sites=len(paths), state=state, state_reject=bad,
                pure=clean, nodes=sum(len(d["nodes"]) for d in defs.values()),
                aliases=[list(a) for a in sorted(actual)])
