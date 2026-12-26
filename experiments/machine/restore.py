"""Swap CPUs, firmware and IO page, then restore each in one interpreter session."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..interconnect.edits import clean, message, normalized, vectors
from ..mcu import firmware as poll, replay, system as board
from ..mcu.edits import CLOCK
from ..rtl_map.__main__ import check_files, invoke
from ..stage7d.check_session import request
from ..stage7d.edits import finish, launch
from ..stage7d.long_session import apply
from . import firmware, generate, system

ORDER = ("legacy", "poll", "traps", "moved", "traps", "poll", "legacy")


def snapshot(name):
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        if name == "legacy":
            _, graph, _ = replay.project(path, "full")
        else:
            _, graph, _ = generate.project(path, name)
        if name in ("legacy", "poll"):
            image, info = poll.build(path / "firmware", True)
            rows = board.trace("full", image) if name == "legacy" else system.poll_rows(image)
        else:
            base = 0x2000 if name == "moved" else 0x1000
            image, info = firmware.build(path / "firmware", base)
            rows = system.trace(image, base)
        files = {p.name: p.read_text() for p in path.glob("*.xdl")}
    files.update({"read.jsonl": vectors(rows), "board.xdlt": CLOCK})
    return files, set(graph), len(rows), info["elf_sha256"]


def expected(previous, name, active):
    if previous is None:
        return active
    if "legacy" in (name, previous):
        cpu = {"Core32"} if name == "legacy" else {"MachineCore32", "MachineCsr"}
        return cpu | {"CoreAxi", "CoreFabric", "Mcu"}
    if "moved" in (name, previous):
        word = 2049 if name == "moved" else 1025
        return {"Mcu", "Fabric", "CoreAxi", "CoreFabric", f"AxiBridge$CLEAR_WORD${word}"}
    return set()


def walk(binary, folder, process, *, order=ORDER, build=snapshot, invalidated=expected,
         same_firmware=(("poll", "legacy"),)):
    files, fingerprints, history = {}, {}, []
    previous = None
    for name in order:
        current, active, count, elf = build(name)
        changed = invalidated(previous, name, active)
        apply(folder, files, current)
        files = current
        req = message("Mcu.xdl", files, ["ir", "map", "v", "sv", "timing"])
        if previous is not None:
            invoke(folder, binary, req, "--verify-map", "map",
                   error="E_STALE_MAP" if changed else None)
        reply = request(process, req)
        if not reply["ok"]:
            raise ValueError(reply["diagnostic"])
        if (sorted(reply["rebuilt"]) != sorted(changed)
                or sorted(reply["reused"]) != sorted(active-changed)
                or reply["plan_reused"] is not (not changed)
                or reply["timing_rebound"] is not bool(changed)):
            raise ValueError(f"{previous}->{name}: unexpected rebuild {reply['rebuilt']}")
        summary = dict(status="ok", engine="interpreter", samples=count, checked=count)
        if len(reply["trace"]) != count+1 or reply["trace"][-1] != summary:
            raise ValueError(f"{name}: incomplete replay")
        fresh, _ = clean(binary, files, req)
        if fresh != normalized(reply):
            raise ValueError(f"{name}: stale incremental result")
        check_files(folder, binary, req, reply["artifacts"])
        fingerprint = sha256(fresh.encode()).hexdigest()
        if fingerprints.setdefault(name, (elf, fingerprint)) != (elf, fingerprint):
            raise ValueError(f"{name}: restoration changed the ELF or response")
        for current_profile, original in same_firmware:
            if name == current_profile and elf != fingerprints[original][0]:
                raise ValueError(f"{name}: firmware drifted between cores")
        history.append(dict(profile=name, samples=count, rebuilt=reply["rebuilt"],
                            plan_reused=reply["plan_reused"], elf_sha256=elf,
                            response_sha256=fingerprint))
        previous = name
    return history


def main(description=__doc__, order=ORDER, **options):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        parser.error("choose a separate output path")
    digest = sha256(binary.read_bytes()).hexdigest()
    with TemporaryDirectory() as tmp, launch(Path(tmp), [binary, "--session-v1"]) as process:
        try:
            history = walk(binary, Path(tmp), process, order=order, **options)
            finish(process, 0)
        finally:
            if process.poll() is None:
                process.kill()
    if sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during replay")
    if args.json:
        report = dict(compiler=digest, configurations=history)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(" -> ".join(order), "matched clean builds")


if __name__ == "__main__":
    main()
