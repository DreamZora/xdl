"""Compare full PollSoc observations with V1 cold starts and one continuous session."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...conv.edits.session import session
from ...r5.edits import fingerprint, rebuild, sources
from ...r5.edits.checks import save, verify
from ...stage7a.runner import invoke, success
from ...stage7d.long_session import apply, encode
from ...stage7d.measure import digest
from . import IMAGES, ORDER, decode, fixture, snapshot


def paired(work, compiler, warm, top, previous, files, trace):
    msg = dict(version=1, top=top, libs=sorted(sources(files).keys()-{top}), images=IMAGES,
               engine="interpreter", sim="vectors.jsonl", emit=["ir", "map", "sv", "v"])

    def request(proc):
        proc.stdin.write((encode(msg)+"\n").encode())
        proc.stdin.flush()
        return decode(proc.stdout.readline(128*1024*1024), files, trace)

    with session(work, compiler, errors=trace is None) as cold:
        fresh = request(cold)
    cached = request(warm)
    if trace is None:
        if cached != fresh:
            raise ValueError("different rejection across sessions")
        return cached["diagnostic"]
    art = cached["artifacts"]
    if encode(fresh["artifacts"]) != encode(art):
        raise ValueError("warm result differs from a cold start")
    modules = art["ir"]["definitions"]
    graph = {k: {i: c["definition"] for i, c in d.get("instances", {}).items()}
             for k, d in modules.items()}
    changed = rebuild(previous, files, graph)
    for response, rebuilt in ((cached, changed), (fresh, set(graph))):
        if (response["top"] != Path(top).stem or sorted(response["rebuilt"]) != sorted(rebuilt)
                or sorted(response["reused"]) != sorted(graph.keys()-rebuilt)
                or response["plan_reused"] is not (not rebuilt)):
            raise ValueError(f"expected {sorted(rebuilt)}, got {response['rebuilt']}")
    return art, dict(rebuilt=sorted(changed), reused=len(graph)-len(changed))


def run(work, compiler, warm):
    baseline = fixture(compiler, True)
    new = fixture(compiler, False)
    previous, on_disk, prior = {}, {}, None
    results, steps = {}, []
    for label in ORDER:
        base, args, _, traces = baseline if label == "basic" else new
        files = snapshot(base, label)
        apply(work, on_disk, files)
        on_disk = files
        result = paired(work, compiler, warm, args[0], previous, files, traces.get(label))
        if label == "invalid":
            steps.append(dict(label=label, diagnostic=result))
            continue
        outputs, step = result
        fingerprints = {k: fingerprint(v if isinstance(v, str) else encode(v)) for k, v in outputs.items()}
        record = dict(images=outputs["map"]["images"], outputs=fingerprints, trace_sha256=traces[label],
                      manifest_sha256=fingerprint(files["project.json"]))
        if label not in results:
            results[label] = record
            save(work, label, outputs)
        elif record != results[label]:
            raise ValueError(f"{label}: different restored output or trace")
        cmd = [compiler, *args]
        ok = success(invoke(work, cmd, "--verify-map", label+".map",
                            "--verify-sv", label+".sv", "--verify-v", label+".v"))
        if json.loads(ok) != dict(ok=True, top=Path(args[0]).stem, verified=["map", "sv", "v"]):
            raise ValueError("incomplete delivery check")
        if prior and prior != label:
            if "basic" in (prior, label):
                reason = "top"
            else:
                symbol = "CODE" if "both" in (prior, label) else "DATA"
                reason = f'changed input "{symbol}"'
            verify(work, cmd, prior, error=("E_STALE_MAP", reason))
            for ext in ("sv", "v"):
                verify(work, cmd, label, error=(f"E_STALE_RTL: {ext} ",), stale_rtl=(prior, ext))
        steps.append(dict(label=label, **step))
        print(label, len(step["rebuilt"]), "rebuilt", flush=True)
        prior, previous = label, files
    return dict(projects=results, steps=steps, baseline=baseline[2], program=new[2])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with TemporaryDirectory(prefix="xumi-n4a-edits-") as tmp:
        work = Path(tmp)
        with session(work, compiler, errors=True) as warm:
            report = run(work, compiler, warm)
    report["compiler_sha256"] = digest(compiler)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
