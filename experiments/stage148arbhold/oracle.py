"""Independent arrival, cyclic service and receipt ordering model."""
from collections import Counter, deque
from random import Random
from types import SimpleNamespace


def octets(items):
    return int.from_bytes(bytes(items), 'little')


def traffic(n, *, changed=False, public=False):
    name = "packing"
    design = SimpleNamespace(
        top=name, name=name,
        inputs=dict(clk=1, rst=1, online=1, offers=n, cargo=8*n, permit=n, halt=n,
                    receipts=n, labels=8*n, seal=1),
        outputs=dict(offered=n, parcels=8*n, accepted=n,
                     complete=1, manifest=8*n, consumed=n))
    rng = Random((517 if public else 11047) + n)
    all_lanes = (1 << n) - 1
    active = {}
    tickets = {}
    order = deque(range(n))
    # Index the next recipient by source. In the edited version the
    # receipts travel the same wires back, so each origin recovers its own.
    dest = [(i + int(changed)) % n for i in range(n)]
    events, totals = [], Counter()
    age = [0] * n
    served = [0] * n

    def outputs(reset, permit, halt, seal):
        selected = None if reset else next((k for k in order if k in active), None)
        parcel = offered = taken = 0
        if selected is not None:
            j = dest[selected]
            offered = 1 << j
            parcel = active[selected] << (8*j)
            if (permit & offered) and not (changed and halt & offered):
                taken = 1 << selected
        full = not reset and len(tickets) == n
        manifest = octets(tickets[j] for j in dest) if full else 0
        return dict(offered=offered, parcels=parcel, accepted=taken, complete=int(full),
                    manifest=manifest, consumed=all_lanes if full and seal else 0)

    def step(source, returned, permit, *, halt=0, seal=1, reset=0, edge=True):
        for i in range(n):
            if (source >> i) & 1 and i not in active:
                # Deliberately tie low payloads; high bits retain the origin.
                active[i] = (i << 5) + (totals["sent"] // 3) % 32
                totals["sent"] += 1
            if (returned >> i) & 1 and i not in tickets:
                tickets[i] = (i << 5) + (totals["joined"] % 32)
                totals["tickets"] += 1
        pins = dict(clk=0, rst=reset, online=1-reset, offers=sum(1 << i for i in active),
                    cargo=octets(active.get(i, 0xa5) for i in range(n)), permit=permit, halt=halt,
                    receipts=sum(1 << i for i in tickets),
                    labels=octets(tickets.get(i, 0x77) for i in range(n)), seal=seal)
        pre = outputs(reset, permit, halt, seal)
        events.append((pins, pre))
        if not edge:
            totals["stopped"] += 1
            return

        if reset:
            totals["cancelled"] += len(active)
            totals["cancelled_receipts"] += len(tickets)
            order.clear()
            order.extend(range(n))
            age[:] = [0] * n
        elif active:
            recipient = next(k for k in order if k in active)
            j = dest[recipient]
            if pre["accepted"]:
                totals["delivered"] += 1
                served[j] += 1
                totals["other_paused"] += int(changed and bool(halt))
                for k in active:
                    age[k] = age[k]+1 if k != recipient else 0
                    assert age[k] < n
                    totals["max_preemptions"] = max(totals["max_preemptions"], age[k])
            else:
                totals["stalled"] += 1
                totals["own_paused"] += int(changed and bool(halt & permit & (1 << j)))
            while order[0] != recipient:
                order.rotate(-1)
            if pre["accepted"]:
                order.rotate(-1)
        events.append((dict(pins, clk=1), outputs(reset, permit, halt, seal)))
        # Inputs change on the next low level, not between observation phases.
        if reset:
            active.clear()
            tickets.clear()
        else:
            if pre["accepted"]:
                del active[recipient]
            if pre["consumed"]:
                totals["joined"] += 1
                tickets.clear()
            elif pre["complete"]:
                totals["held_manifest"] += 1

    step(0, 0, 0, reset=1)
    # Reverse arrivals, add a higher-priority offer while the last port is
    # blocked. Let the stalled item move only after all sources are active.
    step(1 << (n-1), 1 << (n-1), 0)
    step(1, 0, 0, edge=False)
    step(all_lanes, all_lanes, 0, seal=0)
    step(0, 0, all_lanes, halt=1, seal=0)
    step(0, 0, all_lanes, halt=1 << (n-1))
    for i in range(n*3):
        step(all_lanes, 1 << (n-1-i % n), all_lanes)
    step(all_lanes, all_lanes, 0, seal=0)
    step(0, 0, 0, reset=1)
    for i in range(18 if public else 167):
        step(rng.randrange(1 << n), rng.randrange(1 << n), rng.randrange(1 << n),
             halt=rng.randrange(1 << n), seal=rng.randrange(2),
             reset=int(i in (77, 113)), edge=i % 13 != 4)
    step(0, all_lanes, all_lanes)
    for _ in range(n):
        step(0, 0, all_lanes)
    assert not active and not tickets and min(served)
    assert totals["delivered"] + totals["cancelled"] == totals["sent"]
    assert totals["joined"]*n + totals["cancelled_receipts"] == totals["tickets"]
    assert totals["max_preemptions"] == n-1
    if changed:
        assert totals["own_paused"] and totals["other_paused"]
    return design, events, dict(totals, served=served)
