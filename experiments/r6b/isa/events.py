"""Reconstruct actual transactions and commits from pre-edge observations."""
from ...rv32.contract import BASE
from ...rv32.core.oracle import retirement
from . import Port, exception

FIELDS = ("pc", "insn", "next_pc", "rd_we", "rd", "rd_data", "mem_addr", "rmask", "wmask", "mem_data")


def inspect(case, rows, pipe, profile):
    stats = dict(cycles=len(rows)-1, commits=0, data=0, fetches=0, overlaps=0,
                 held_offers=0, discarded=0, discarded_errors=0, traps=0)
    port = Port(case, profile)
    pending = instruction = access = None
    discard = False
    pc = BASE

    def require(ok, reason):
        if not ok:
            raise ValueError(f"{case.name}/{profile} sample {n}, commit {stats['commits']}, "
                             f"PC {pc:#x}: {reason}")

    for n, (pins, after, pre) in enumerate(rows, 1):
        require(pins["rst"] == int(n == 1), "reset")
        if n == 1:
            continue
        require(not stats["traps"], "traffic after terminal trap")
        require(pre["rsp_ready"] == int(pending is not None), "response without accepted request")
        require(not (pre["req_valid"] and pending), "second outstanding request")
        require(port.drive(pre) == pins, "different response, request timing or invalid payload")

        if pre["retire"]:
            require(instruction == (pc, pre["insn"]) and not pending, "missing fetch or pending transfer")
            require(not pre["trap"] and stats["commits"] < len(case.commits), "unexpected retirement")
            commit = case.commits[stats["commits"]]
            want = retirement(commit)
            for key in FIELDS:
                require(pre[key] == want[key], f"{key} expected {want[key]}, observed {pre[key]}")
            require(access == commit.memory, "missing or incorrect data reply")
            pc = commit.next_pc
            instruction = access = None
            stats["commits"] += 1
            if pre["req_valid"]:
                require(pipe and pre["fetch"] and pre["addr"] == commit.pc+4, "unexpected overlap")
                discard = pre["addr"] != pc
                stats["overlaps" if pins["req_ready"] else "held_offers"] += 1
        if pre["trap"]:
            require(case.fault and n == len(rows) and not pending and not discard, "unexpected trap")
            trap, saved = exception(case)
            expected = None if case.fault == 4 else (pc, trap["insn"])
            require(instruction == expected, "trap before the matching fetch")
            require(all(pre[k] == v for k, v in trap.items()), "incorrect exception")
            require(all(after[k] == v for k, v in saved.items()), "incorrect saved trap state")
            stats["traps"] += 1
        if pre["req_valid"] and pins["req_ready"]:
            op, addr, data, failed = port.events[-1]
            if op == "F":
                require(instruction is None and (addr == pc) != discard, "wrong fetch address")
                stats["fetches"] += 1
            else:
                require(instruction is not None and not access and not discard, "wrong-path data access")
                stats["data"] += 1
            pending = op, addr, pre["strb"], data, failed
        if pins["rsp_valid"]:
            op, addr, mask, data, failed = pending
            if discard:
                require(op == "F", "discarded a data response")
                stats["discarded"] += 1
                stats["discarded_errors"] += pins["rsp_error"]
                discard = False
            elif failed:
                require(after["trap"] and pins["rsp_error"], "dropped fault")
            elif op == "F":
                instruction = addr, data
            else:
                access = op, addr, mask, data
            pending = None

    require(stats["commits"] == len(case.commits) and stats["traps"] == bool(case.fault),
            "incomplete program")
    require(not (pending or discard or access), "unfinished transfer")
    port.finish()
    return stats
