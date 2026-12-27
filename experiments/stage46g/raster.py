"""Preserve Sobel timing, then pair gradients with a separate threshold stream."""
from collections import Counter, deque
from random import Random

from ..rtl_map.audit import require
from ..stage13.cases import Case
from ..video import H, PORTS, W
from ..video.oracle import Stream, convolve, coverage, suite

INPUTS = dict(clk=1, rst=1, valid_pixel=1, pixel=8, valid_limit=1, threshold=8,
              ready_gray=1, ready_mask=1)
OUTPUTS = dict(ready_pixel=1, ready_limit=1, valid_gray=1, gray=15, valid_mask=1, mask_out=8)


def edge_case():
    rows, frames = suite()

    def known(pins):
        return {k: v["value"] for k, v in pins.items()} if pins else dict.fromkeys(PORTS[1], 0)

    vectors = [(row["inputs"], known(row["after"]), known(row["before"])) for row in rows]
    return Case("VideoEdge", {}, dict(clk=1, **PORTS[0]), PORTS[1], vectors), coverage(rows, frames)


class Timing:
    def __init__(self):
        self.image = Stream()
        self.levels = deque()
        self.point = self.gray = self.mask = None
        self.coverage = Counter()

    def observe(self, x):
        space = (self.gray is None or x["ready_gray"]) and (self.mask is None or x["ready_mask"])
        move = bool(space and self.levels and self.point is not None)
        issue = self.point is None or move
        out = dict(ready_pixel=self.image.observe(issue)["ready_in"]["value"],
                   ready_limit=int(len(self.levels) < 2), valid_gray=int(self.gray is not None),
                   gray=self.gray or 0, valid_mask=int(self.mask is not None), mask_out=self.mask or 0)
        return out, move, issue

    def tick(self, pixel=None, level=None, gray=1, mask=1, rst=0):
        x = dict(rst=rst, valid_pixel=int(pixel is not None), pixel=91 if pixel is None else pixel,
                 valid_limit=int(level is not None), threshold=237 if level is None else level,
                 ready_gray=gray, ready_mask=mask)
        before, move, issue = self.observe(x)
        if rst:
            self.levels.clear()
            self.point = self.gray = self.mask = None
        else:
            if gray:
                self.gray = None
            if mask:
                self.mask = None
            incoming = level is not None and before["ready_limit"]
            result = self.image.result
            if move:
                p = self.point
                tag = ((p["last_out"] * 8 + p["y"]) * 8 + p["x"])
                self.gray = tag*256 + p["strength"]
                self.mask = tag*2 + int(p["strength"] >= self.levels.popleft())
                self.point = None
                self.coverage["fork_replace"] += int(bool(before["valid_gray"] or before["valid_mask"]))
                self.coverage["join_replace_both"] += int(result is not None and (bool(self.levels) or incoming))
            if incoming:
                self.levels.append(level)
            if issue:
                self.point = result
            self.coverage["point_wait"] += int(self.point is not None and not self.levels)
            self.coverage["level_wait"] += int(self.point is None and bool(self.levels))
            self.coverage["skid_full"] += int(len(self.levels) == 2)
        self.image.edge(pixel, int(issue), rst)
        return x, self.observe(x)[0], before


def audit(rows):
    # End-to-end accounting has no DUT slots, stage control, or timing model.
    frame, pending, levels = [], deque(), deque()
    outputs = {"gray": deque(), "mask": deque()}
    stats = Counter()
    held = {}
    for i, (x, after, before) in enumerate(rows, 1):
        if x["rst"]:
            stats["drop_points"] += len(pending)
            stats["drop_levels"] += len(levels)
            stats["drop_gray"] += len(outputs["gray"])
            stats["drop_mask"] += len(outputs["mask"])
            for q in (frame, pending, levels, held, *outputs.values()):
                q.clear()
            require(not (after["valid_gray"] or after["valid_mask"]), f"reset {i}")
            continue
        for ch, key in (("pixel", "pixel"), ("limit", "threshold"),
                        ("gray", "gray"), ("mask", "mask_out")):
            a, b = (before, x) if ch in outputs else (x, before)
            valid, ready = a["valid_"+ch], b["ready_"+ch]
            if ch in held:
                require(valid and held.pop(ch) == a[key], f"changed {ch} at {i}")
            if valid and not ready:
                held[ch] = a[key]
                stats["stall_"+ch] += 1
                if ch in outputs and a[key] >> (14 if ch == "gray" else 7):
                    stats["tail_stall_"+ch] += 1
            if not valid or not ready:
                continue
            stats[ch] += 1
            if ch == "pixel":
                y, col = divmod(len(frame), W)
                frame.append(x[key])
                if min(y, col) >= 2:
                    pending.append(convolve(frame, col-2, y-2))
                if len(frame) == W*H:
                    frame.clear()
            elif ch == "limit":
                levels.append(x[key])
            else:
                require(outputs[ch] and outputs[ch].popleft() == a[key], f"delivery {ch} at {i}")
                stats["frames_"+ch] += (a[key] >> (14 if ch == "gray" else 7))
                if ch == "mask":
                    stats["ones"] += a[key] % 2
        while pending and levels:
            item = pending.popleft()
            marker = (item["last_out"] << 6) | (item["y"] << 3) | item["x"]
            outputs["gray"].append(marker << 8 | item["strength"])
            outputs["mask"].append(marker << 1 | int(item["strength"] >= levels.popleft()))
            stats["pairs"] += 1
    require(not any([frame, pending, levels, held, *outputs.values()]), "incomplete drain")
    return dict(stats)


def mask_case():
    m = Timing()
    rows = [m.tick(rst=1)]
    # Reset with only a threshold, only gradients, then one unconsumed copy
    # on either output. Do not attempt to retract a copy already consumed.
    rows.extend([m.tick(level=127), m.tick(rst=1)])
    for blocked in ("level", "gray", "mask"):
        for pixel in range(22):
            level = None if blocked == "level" else 16
            rows.append(m.tick(pixel, level, int(blocked != "gray"), int(blocked != "mask")))
            if not rows[-1][2]["ready_pixel"]:
                break
        rows.append(m.tick(rst=1))

    _, frames = suite()
    rng = Random(4607)
    pixels = deque(value for frame in frames for value in frame)
    levels = deque([16, 0, 255, *[rng.randrange(256) for _ in range(147)]])
    pixel = level = None
    tail = Counter()
    for t in range(2000):
        if pixels and pixel is None and (t < 50 or rng.randrange(5)):
            pixel = pixels.popleft()
        if levels and level is None and (t < 50 or rng.randrange(3)):
            level = levels.popleft()
        ready = {}
        for name, word, bit in (("gray", m.gray, 14), ("mask", m.mask, 7)):
            if word and word >> bit and tail[name] < 4:
                ready[name] = 0
                tail[name] += 1
            else:
                ready[name] = 1 if t < 50 else int(rng.randrange(4) != 0)
        row = m.tick(pixel, level, **ready)
        rows.append(row)
        if row[2]["ready_pixel"]:
            pixel = None
        if row[2]["ready_limit"]:
            level = None
        if not pixels and not levels and pixel is None and level is None:
            break
    else:
        raise ValueError("input did not drain")
    rows.extend(m.tick() for _ in range(8))
    return Case("EdgeMask", {}, INPUTS, OUTPUTS, rows), audit(rows) | dict(m.coverage)
