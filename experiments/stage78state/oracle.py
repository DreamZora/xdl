"""A bit-list reference model, independent of the simulated circuit."""
from collections import Counter

FULL = 0x1ff
OUTPUTS = ("now_q", "saved_q", "old_q", "new_q")
WIDTHS = dict(nclk=1, rst_n=1, naddr=2, ndata=9, nwe=1, nmask=9,
              pclk=1, rst=1, paddr=2, pdata=9, pwe=1, pmask=9, pread=1)


def schedule():
    """Inputs are complete snapshots. Both clocks idle between active events."""
    pin = dict(nclk=1, rst_n=0, naddr=0, ndata=FULL, nwe=1, nmask=FULL,
               pclk=0, rst=1, paddr=0, pdata=0, pwe=1, pmask=FULL, pread=1)
    rows = []

    def event(name, **changes):
        pin.update(changes)
        if pin.keys() != WIDTHS.keys() or any(not 0 <= pin[k] < (1 << w) for k, w in WIDTHS.items()):
            raise ValueError(name)
        rows.append((name, pin.copy()))

    def pulse(name, n=True, p=True, **changes):
        event(name, nclk=int(not n), pclk=int(p), **changes)
        event("idle", nclk=1, pclk=0)

    event("assert")
    pulse("reset_blocks_both")
    event("release_stopped", rst_n=1, rst=0)
    pulse("only_rise", n=False, pdata=0x105, pmask=0x10f)
    pulse("release_one", pdata=0x0b0, pmask=0xf0)
    event("reassert_stopped", rst_n=0)
    event("retry_stopped", rst_n=1)
    pulse("hold_and_write", n=False, pread=0, pmask=FULL, pdata=0x146)
    pulse("retry_one", pread=1, pwe=0)
    pulse("retry_two", p=False)
    pulse("first_commit", nmask=0x155, ndata=0x114, paddr=1, pdata=0x155, pmask=0x155, pwe=1)
    pulse("merge", nmask=0xaa, ndata=0x8a, pdata=0xaa, pmask=0xaa)
    pulse("no_write", nwe=0, pwe=0)
    event("sync_assert_idle", rst=1, nwe=1, pwe=1, ndata=0, pdata=0, nmask=FULL, pmask=FULL)
    pulse("assert_on_edges", rst_n=0)
    event("idle_release", rst=0, rst_n=1)
    pulse("prohibited_first", pwe=0)
    pulse("prohibited_second", p=False)
    pulse("enabled_third", naddr=1, ndata=0x105)
    event("read_zero_stopped", naddr=0)
    pulse("out_of_bounds", naddr=3, paddr=3, pwe=1)
    pulse("zero_mask", naddr=2, paddr=2, nmask=0, pmask=0)
    # Populate and revisit every address. The nine single-bit writes also
    # force partially known zero bits, distinguishable from unknown bits.
    for bit in range(9):
        pulse("one_bit", nmask=1 << bit, pmask=1 << (8-bit), ndata=0x093, pdata=0x10a)
    for addr in range(3):
        pulse("final_scan", naddr=addr, paddr=addr, nwe=0, pwe=0)
    return rows


def text(bits):
    return "".join(reversed(bits))


def known_bits(binary):
    return dict(known=int("".join("0" if bit == "x" else "1" for bit in binary), 2),
                value=int(binary.replace("x", "0"), 2))


class Bank:
    def __init__(self):
        self.words = [["x"] * 9 for _ in range(3)]

    def read(self, addr):
        return text(self.words[addr]) if addr < 3 else "0" * 9

    def write(self, addr, data, mask):
        if addr < 3:
            for i in range(9):
                if mask & (1 << i):
                    self.words[addr][i] = str((data >> i) & 1)


def reference(rows):
    neg, pos = Bank(), Bank()
    saved = old = new = "x" * 9
    remaining = None
    last = {}
    states, counts = [], Counter()
    for label, pin in rows:
        fall = last.get("nclk") == 1 and pin["nclk"] == 0
        rise = last.get("pclk") == 0 and pin["pclk"] == 1
        counts["both" if rise and fall else "rise" if rise else "fall" if fall else "idle"] += 1
        if not pin["rst_n"]:
            saved = "0" * 9
            remaining = 2
            if fall and last.get("rst_n") == 1 and pin["nwe"]:
                counts["assert_and_write"] += 1
        elif fall:
            if remaining is None:
                raise ValueError("release without an assertion")
            if remaining:
                remaining -= 1
                counts["held_falls"] += 1
            else:
                saved = neg.read(pin["naddr"])
                if pin["nwe"]:
                    neg.write(pin["naddr"], pin["ndata"], pin["nmask"])
        if rise:
            if pin["rst"]:
                old = new = "0" * 9
            else:
                before = pos.read(pin["paddr"])
                if pin["pwe"]:
                    pos.write(pin["paddr"], pin["pdata"], pin["pmask"])
                    if not pin["pread"]:
                        counts["hold_with_write"] += 1
                if pin["pread"]:
                    old, new = before, pos.read(pin["paddr"])
        state = dict(now_q=neg.read(pin["naddr"]), saved_q=saved, old_q=old, new_q=new)
        counts["partly_known"] += sum("x" in word and word != "x"*9 for word in state.values())
        states.append(state)
        last = pin
    return states, dict(counts)


def edge_only():
    """A single active domain, two held edges, one write, one reset-edge attempt."""
    base = schedule()[0][1]
    events = [(1, 0), (1, 1), (0, 1), (1, 1), (0, 1), (1, 1), (0, 1), (1, 1), (0, 0)]
    return [("reset_edge", base | dict(nclk=clk, rst_n=reset, ndata=0x19e if reset else 0))
            for clk, reset in events]
