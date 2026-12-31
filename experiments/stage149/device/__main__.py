"""Check two address distributions on the same HX8K bitstream per policy."""
import argparse
from collections import Counter
import json
from pathlib import Path
from shutil import which

from experiments.stage33b.__main__ import run
from experiments.stage36a.oracle import require
from experiments.stage101.devices.boot import count
from experiments.stage119.device.__main__ import timing
from experiments.stage119.device.pins import unpack
from experiments.stage132.physical.__main__ import route
from experiments.stage138.device.__main__ import HERE as DEVICE, prepare, replay_writes, simulate
from experiments.verified_system.check import cells
from . import pins

HERE = Path(__file__).resolve().parent


def samples(requests, policy):
    """Only the independently held byte values, never the shadow RAMs or tags."""
    q = [0, 0]
    table = {}
    priority = 0
    rows = []
    counts = Counter()

    def edge(pins):
        nonlocal priority
        patches = [dict(), dict()]
        for i in range(4):
            port = i // 2
            if (pins['we'] >> port) & (pins['mask'] >> i) & 1:
                row = (pins['wa'] >> (8 * port)) & 255
                patches[port][2 * row + i % 2] = (pins['data'] >> (8 * i)) & 255
        pending = sum(1 << i for i in range(2) if patches[i])
        overlap = int(not patches[0].keys().isdisjoint(patches[1]))

        def observe():
            grant = pending
            if pins['rst']:
                grant = 0
            elif pending == 3:
                same_bank = (pins['wa'] & 1) == (pins['wa'] >> 8 & 1)
                if policy == 'arbitrate' or (policy == 'banked' and same_bank):
                    grant = 1 << priority
                elif overlap:
                    grant = 0
            return dict(q=q[0] | (q[1] << 8), grant=grant, collision=overlap)

        before = observe()
        grant = before['grant']
        if pins['rst']:
            priority = 0
            q[:] = [0, 0]
        else:
            for i in range(2):
                if pins['re'] >> i & 1:
                    q[i] = table[(pins['ra'] >> (9 * i)) & 511]
                    counts['reads'] += 1
            for i in range(2):
                if grant >> i & 1:
                    table.update(patches[i])
                    if grant != 3:
                        priority = 1 - i
                    counts['bytes'] += len(patches[i])
                    counts['accepted'] += 1
            counts['collision'] += overlap
            counts['dual'] += int(grant == 3)
        rows.append(dict(inputs=pins, before=before if rows else None, after=observe()))
        return pending & ~grant

    for pins in requests:
        blocked = edge(pins)
        for port in (1, 2):
            if blocked & port:
                require(not edge(dict(pins, re=0, we=port)), 'unserved retry')
                counts['retries'] += 1
    return rows, dict(counts, cycles=len(rows))


def build(work, compiler, policy):
    """Generate a reference design, then map, route and read back once."""
    blocks = {f"bank_{w}_{r}": (w, r)
              for w in range(1 if policy == 'arbitrate' else 2) for r in range(2)}
    profile = HERE if policy == 'banked' else DEVICE
    io = prepare(work, [])
    run(work, compiler, "memory", "generate", profile / (policy + ".toml"), "--out", "generated")
    mapped = json.loads(run(work, compiler, "mapping", "generated/capture.xum",
                             "--target", profile / "hx8k.toml", "--require", "ram",
                             "--yosys", which("yosys"), "--abc", which("yosys-abc"),
                             "--out", "delivery"))
    require(set(mapped["matches"]["ram"]) == {k + ".0.0" for k in blocks}, mapped["matches"])
    for name in ("mapped.json", "mapped.v"):
        (work / name).symlink_to("delivery/" + name)
    mapped = count(cells(work / "mapped.json", "capture"))
    require(mapped["SB_RAM40_4K"] == len(blocks), mapped)
    placed = route(work)
    routed = count(placed)
    require(routed["ICESTORM_RAM"] == len(blocks) and routed["SB_IO"] == io, routed)
    sites = {k: placed[k + ".0.0_RAM"]["attributes"]["NEXTPNR_BEL"] for k in blocks}
    probes = {k: (blocks[k], tile) for k, tile in zip(blocks, unpack(work, sites.values()), strict=True)}
    return probes, dict(mapped=mapped, routed=routed, sites=sites, **timing(work))


def replay(work, compiler, rows, costs, probes, stats, policy):
    prepare(work, rows)
    for name in ('mapped.v', 'routed.v', 'chip.v'):
        (work / name).symlink_to('../' + name)
    trace = run(work, compiler, "selected/capture.xum", "--events", "events.jsonl").splitlines()
    complete = dict(status="ok", events=2 * len(rows), checked=2 * len(rows) - 1,
                    engine="interpreter")
    require(len(trace) == 2 * len(rows) + 1 and json.loads(trace[-1]) == complete, "Xumi events")
    simulate(work, "mapped", "capture", dict(costs['mapped'], capture=1), rows)
    simulate(work, "routed", "top", dict(costs['routed'], top=1, SB_RAM40_4K=len(probes)), rows)
    traces, at_reset = pins.check(work, rows, probes, policy)
    report = replay_writes(work, compiler, traces)
    require(sum(report['writes'].values()) == 112 and sum(report['bits'].values()) == 1280
            and at_reset == len(probes), report)
    # The injected duplicate did not change the design; restore the original observations.
    original = json.loads(run(work, compiler, 'replay', 'writes', 'bank_0_0.json'))
    require(original['status'] == 'matched', original)
    return dict(**stats, **report, at_reset=at_reset, observations=complete['checked'])


def selection(work, compiler, policy, profile, stats, fastest):
    def command(name):
        return [compiler, 'memory', 'select', HERE / 'capture.toml', '--requests',
                HERE / (name + '.jsonl'), '--select', policy, '--out', 'selected']

    report = json.loads(run(work, *command(profile)))
    require(report['status'] == 'selected' and report['selected'] == policy
            and report['fastest_on_trace'] == [fastest], report)
    chosen, = [r for r in report['candidates'] if r['strategy'] == policy]
    expected = dict(compatible=True, batches=42, read_mode='read_old', latency=1,
                    cycles=stats['cycles'], retries=stats['retries'], accepted=stats['accepted'],
                    reads=stats['reads'], collisions=stats['collision'], dual_grants=stats['dual'],
                    first_unknown=None, banks=2 if policy == 'arbitrate' else 4,
                    ram_bits=16384 if policy == 'parallel' else 8192)
    require(chosen.items() >= expected.items(), (chosen, expected))
    for item in ('capture.xum', 'capture.json'):
        require((work / 'selected' / item).read_bytes() ==
                (work.parent / 'generated' / item).read_bytes(), ('model differs', policy, item))
    # Different access pattern, same netlist. Only the lock should change.
    other = 'dense' if profile == 'sparse' else 'sparse'
    bad = run(work, *command(other), '--check', status=1, log='stale.log')
    require(not bad and 'stale selected/selection.lock' in (work / 'stale.log').read_text(),
            'a changed workload must invalidate the lock')
    checked = json.loads(run(work, *command(profile), '--check'))
    require(checked == dict(report, status='checked'), 'restore selected policy')
    (work / 'selection.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')


def exercise(root, compiler):
    profiles = {name: [json.loads(s) for s in (HERE / (name + '.jsonl')).read_text().splitlines()]
                for name in ('sparse', 'dense')}
    require(all((a | {'wa': b['wa']}) == b for a, b in zip(*profiles.values(), strict=True)),
            'only write addresses may change')
    reports = {}
    readback = {}
    costs_by_profile = dict(banked=dict(sparse=48, dense=64), arbitrate=dict(sparse=66, dense=66),
                            parallel=dict(sparse=46, dense=78))
    for policy, cycles in costs_by_profile.items():
        work = root / policy
        work.mkdir()
        probes, costs = build(work, compiler, policy)
        reports[policy] = costs.copy()
        for name, requests in profiles.items():
            rows, stats = samples(requests, policy)
            require(stats['accepted'] == 56 and stats['bytes'] == 80
                    and stats['cycles'] == cycles[name] and stats['collision'] == dict(sparse=2, dense=18)[name],
                    stats)
            here = work / name
            here.mkdir()
            fastest = min(costs_by_profile, key=lambda p: costs_by_profile[p][name])
            selection(here, compiler, policy, name, stats, fastest)
            reports[policy][name] = replay(here, compiler, rows, costs, probes, stats, policy)
            final = [r['after']['q'] for r in rows[-8:]]
            require(final == readback.setdefault(name, final), 'different final bytes')
            print(policy, name, stats, flush=True)
    return reports


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    result = exercise(args.out.resolve(), args.compiler.resolve(strict=True))
    (args.out / 'results.json').write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
