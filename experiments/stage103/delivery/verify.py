"""Reconcile the pair with the trusted Git revision, before executing the relinker."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib

from experiments.release_bom import LIBC, SOURCES, safe
from experiments.stage72 import TARGET, digest, encode, read_members, require

from . import CODE, FEATURES, KIT, MATERIALS, PUBLIC, SHIPPED, TARGET_DEPS, VERSION, extract
from .isolate import DESIGNS, FORMATS


def sources(rev):
    with TemporaryDirectory() as temp:
        tree = Path(temp)
        extract(rev, tree, *CODE)
        inputs = {"source/" + str(path.relative_to(tree)): path.read_bytes()
                  for path in tree.rglob("*") if path.is_file()}
        extract(rev, tree, "stdlib", *SHIPPED.values())
        kit = {k: (tree / name).read_bytes() for k, name in SHIPPED.items()}
        kit.update({str(path.relative_to(tree)): path.read_bytes() for path in (tree / "stdlib").rglob("*.xdl")})
        return kit, inputs


def check_kit(rev, kit, files, compiler):
    require(kit.keys() == files.keys() | {"candidate.json", "xdl", "dependencies.json"}, "kit members")
    require(all(kit[k] == value for k, value in files.items()), "kit source mismatch")
    require(digest(kit["xdl"]) == compiler, "compiler")
    require(digest(kit["dependencies.json"]) == TARGET_DEPS, "target packages")
    info = json.loads(kit["candidate.json"])
    require(info["commit"] == rev and info["version"] == VERSION and info["target"] == TARGET
            and info["channel"] == "local-candidate" and type(info["schema"]) is int and info["schema"] == 1,
            "candidate identity")
    require(info["features"] == FEATURES and info["libraries"] == PUBLIC, "candidate scope")
    require(info["sha256"] == {k: digest(v) for k, v in kit.items() if k != "candidate.json"}, "kit digests")
    return info


def review(rev, kit, materials):
    prescribed, inputs = sources(rev)
    safe(materials)
    record = json.loads(materials["inventory.json"])
    require(record["files"] == {k: digest(v) for k, v in materials.items() if k != "inventory.json"},
            "material inventory")
    require(inputs == {k: v for k, v in materials.items() if k.startswith("source/")}, "compiler sources")
    require({k[6:]: digest(v) for k, v in materials.items() if k.startswith("glibc/")} == SOURCES, "glibc sources")
    info = check_kit(rev, kit, prescribed, record["compiler"])
    require(record["revision"] == rev and record["target"] == TARGET and record["version"] == VERSION
            and record["channel"] == info["channel"], "materials identity")
    cargo = tomllib.loads(inputs["source/Cargo.toml"].decode())
    links = record["link"]
    require(info["lock_sha256"] == digest(inputs["source/Cargo.lock"])
            and info["features"] == cargo["features"]["default"]
            and info["version"] == cargo["package"]["version"] and not cargo["package"]["publish"]
            and info["rustc"] == links["rustc"].splitlines()[0], "toolchain mismatch")
    deps = json.loads(kit["dependencies.json"])
    require(deps == {k: {field: meta[field] for field in ("source", "checksum", "license")}
                     for k, meta in links["cargo"].items()}, "locked dependencies")
    for prefix in ("rust", "system", "common", *("cargo/" + name for name in deps)):
        require(any(k.startswith("notices/" + prefix + "/") for k in materials), f"missing notice {prefix}")
    args = json.loads(materials["args.json"])
    objects = [item for item in args if item.endswith(".rcgu.o")]
    require(objects and len(objects) == len(set(objects))
            and set(objects) == links["objects"].keys() == {k for k in materials if k.startswith("objects/")}
            and all(obj["origin"] == "fat-lto" for obj in links["objects"].values())
            and links["system"]["libc.a"]["version"] == LIBC and "-static-pie" in args
            and "-Wl,-z,pack-relative-relocs" in args, "wrong final link")
    return dict(compiler=record["compiler"], rustc=info["rustc"], target=TARGET,
                libraries=info["libraries"], features=info["features"], packages=len(deps),
                notices=sum(name.startswith("notices/") for name in materials), objects=len(objects),
                kit_files=len(kit), material_files=len(materials))


def controls(rev, kit, other):
    """Even recomputing all internal kit digests cannot authorize a different input."""
    fixed, _ = sources(rev)
    compiled = digest(kit["xdl"])
    failed = {}
    for fault, reason in (("extra", "kit members"), ("omit", "kit members"), ("mixed", "kit source mismatch"),
                          ("downgrade", "compiler"), ("defaults", "candidate scope"), ("trial", "candidate scope"),
                          ("unstaged", "candidate identity"), ("release", "candidate identity"),
                          ("inventory", "target packages")):
        changed = kit.copy()
        meta = json.loads(kit["candidate.json"])
        match fault:
            case "extra":
                changed["stdlib/trial.xdl"] = b"trial"
            case "omit":
                del changed["examples/stage63/budgets.xdlt"]
            case "mixed":
                changed["examples/std/LimitStage.xdl"] = other["examples/std/LimitStage.xdl"]
            case "downgrade":
                changed["xdl"] = other["xdl"]
            case "defaults":
                meta["features"].remove("reset-budgets")
            case "trial":
                meta["libraries"]["std.numeric"].append("unapproved")
            case "unstaged":
                meta["commit"] = json.loads(other["release.json"])["commit"]
            case "release":
                meta["channel"] = "stable"
            case "inventory":
                changed["dependencies.json"] = b"{}"
        meta["sha256"] = {k: digest(v) for k, v in changed.items() if k != "candidate.json"}
        changed["candidate.json"] = encode(meta)
        try:
            check_kit(rev, changed, fixed, compiled)
        except ValueError as error:
            require(str(error) == reason, (fault, error))
            failed[fault] = reason
        else:
            raise ValueError(f"accepted rewritten kit: {fault}")
    return failed


def check_coverage(receipt):
    """Do not accept a complete pair with missing or mismatched audit rows."""
    run = receipt["isolation"]
    migration = receipt["migration"]
    link = receipt["relink"]
    require(receipt["builds"] == run["installs"] == 2 and link["compiler"] == receipt["inventory"]["compiler"]
            and link["changed_object_refused"] and link["blink_samples"] == [5, 5], "build/relink evidence")
    require(migration["restored"] and migration["points"] == 20 and migration["samples_per_phase"] == 178
            and len(migration["upgrade"]) == len(migration["downgrade"]) == 4, "migration evidence")
    commands = run["transcript"]
    require(len(commands) == run["commands"] and sum(c["exit"] for c in commands) == run["rejected"]
            and all(c["exit"] == int(c["error"] is not None) for c in commands), "isolation transcript")
    require(set(run["hardware"]) == set(DESIGNS), "missing design")
    accepted = [c["args"] for c in commands if not c["exit"]]
    for top, (stem, samples, _, _, inputs, outputs) in DESIGNS.items():
        args = [f"examples/std/{top}.xdl", "--library-root", "stdlib"]
        total = 2 * samples - 1 if "clk" in inputs else samples
        require(run["hardware"][top] == dict(ports=outputs, observations_per_path=total,
                                             raw=sorted(FORMATS), synthesized=sorted(FORMATS)), top)
        require([*args, "--sim", f"examples/std/{stem}.jsonl"] in accepted
                and all([*args, "--emit", name] in accepted for name in (*FORMATS, "netmap")), top)


def read_pair(dist, receipt):
    """Receipt is supplied by a separate trusted checkout, never by the candidate directory."""
    kit, materials = [(dist / path).read_bytes() for path in (KIT, MATERIALS)]
    require(receipt["archives"] == {KIT: digest(kit), MATERIALS: digest(materials)}, "unrecognized archive")
    report = review(receipt["revision"], read_members(kit), read_members(materials))
    require(receipt["inventory"] == report, "signed-off scope differs")
    check_coverage(receipt)
    return report
