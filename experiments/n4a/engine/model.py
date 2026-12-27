"""Transaction-level expectation built from unrolled N3 coordinates and deadlines."""
from ...conv.oracle import Schedule
from ...conv.reference import convolve
from . import OUTPUTS

IDLE = dict(dict.fromkeys(OUTPUTS, 0), beat_ready=1)
FINISH = 2161


class Engine:
    def __init__(self):
        self.pixels = [None]*189
        self.weights = [None]*135
        self.reset = False
        self.state = None
        self.case = None
        self.due = None

    def observe(self, pins):
        state = self.state
        if state is None:
            return IDLE.copy()
        valid = int(not pins["clear"] and state.received < 486 and state.edge >= self.due)
        out = state.observe({"valid_in": valid})
        store = int(not pins["clear"] and out["valid_out"])
        row = dict(IDLE, finished=out["finished"], beat_valid=valid, beat_ready=out["ready_in"])
        if valid:
            beat = state.log["loads"][state.received]
            # N3 poisons unselected lanes. This producer sends zero instead.
            row.update(a_word=beat["a"] & (0xffffff if beat["mb"] == 8 else 0xffffffff),
                       b_word=beat["b"] & (0xff if beat["nb"] else 0xffffffff))
        if store:
            row.update(store=1, store_index=out["out_addr"], store_sum=out["out_sum"],
                       store_value=out["out_value"])
        index = pins["index"]
        if out["finished"] and index < 175:
            row.update(sum=self.case.sums[index] & 0xffffffff,
                       value=self.case.quantized[index] & 0xff)
        return row

    def _load(self, pins):
        offset = pins["offset"]
        for start, data in ((0x100, self.pixels), (0x200, self.weights)):
            if offset % 4 == 0 and start <= offset < start+len(data):
                first = offset-start
                for lane, v in enumerate(pins["data_in"].to_bytes(4, "little")):
                    if first+lane < len(data):
                        data[first+lane] = v if v < 128 else v-256

    def step(self, pins):
        pre = self.observe(pins) if self.reset else None
        if pins["rst"]:
            self.reset = True
            self.state = self.case = self.due = None
        elif not self.reset:
            raise ValueError("expected initial synchronous reset")
        elif pins["clear"]:
            self.case = convolve("loaded", tuple(self.pixels), tuple(self.weights))
            self.state = Schedule(self.case)
            self.due = 3  # offer before edge +4
        elif self.state is not None and not self.state.done:
            inputs = dict(valid_in=pre["beat_valid"], ready_out=1)
            before = self.state.observe(inputs)
            self.state.tick(inputs, before)
            if before["wr_mask"]:
                self.due = self.state.edge+3
        elif pins["load"]:
            self._load(pins)
        return pins, self.observe(pins), pre
