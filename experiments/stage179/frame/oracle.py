"""Independent frame streams, two input slots and an ordered output ledger."""
from collections import deque

from experiments.stage78lang import require


def interface(mark):
    width = mark + 12
    inputs = dict(rst=1, samples=2*width, valid=2, last=2, take=1, side=8)
    outputs = dict(ready=2, grant=2, word=width, active=1, final_item=1,
                   mark=mark, corner=2, frame_sum=8, echo=8)
    return inputs, outputs


def frames(mark, grouped):
    lengths = (3, 2, 1, 2) if grouped else (1,) * 8
    streams = []
    for lane in range(2):
        data = deque()
        for size in lengths:
            for part in range(size):
                k = len(data) + lane * 8
                tag = ((1 << mark) - 1 - k) % (1 << mark)
                pixels = (0x4c1 + k * 229) % 4096
                data.append(((tag << 12) | pixels, int(part == size-1)))
        streams.append(data)
    return streams


class Ledger:
    def __init__(self):
        self.held = {}
        self.queue = deque()
        self.turn = 0
        self.owner = None
        self.echo = self.partial = 0

    def observe(self, offers):
        available = offers | self.held
        order = [self.owner] if self.owner is not None else [self.turn, 1-self.turn]
        winner = next((lane for lane in order if lane in available), None)
        word, tail = self.queue[0] if self.queue else (0, 0)
        pins = dict(ready=sum(1 << i for i in range(2) if i not in self.held),
                    grant=0 if winner is None else 1 << winner,
                    word=word, active=int(bool(self.queue)), final_item=tail,
                    mark=word >> 12, corner=(word >> 6) & 3,
                    frame_sum=(self.partial + word) % 256 if tail else 0, echo=self.echo)
        return winner, pins

    def advance(self, offers, take, side):
        winner, before = self.observe(offers)
        if take and self.queue:
            word, tail = self.queue.popleft()
            self.partial = 0 if tail else (self.partial + word) % 256
        self.echo = side
        for lane, item in offers.items():
            if before["ready"] & (1 << lane):
                self.held[lane] = item
        if winner is not None:
            self.owner = winner
            if len(self.queue) < 3:
                item = self.held.pop(winner)
                self.queue.append(item)
                if item[1]:
                    self.turn, self.owner = 1 - winner, None
        return before, self.observe(offers)[1]


def suite(mark):
    """All successful samples are checked; a transfer is counted only before its edge."""
    rows = []
    history = {}
    width = mark + 12
    _, outputs = interface(mark)
    blank = dict(rst=1, samples=0, valid=0, last=0, take=0, side=0)

    def emit(pins, before, after):
        for clk, state in enumerate((before, after)):
            rows.append(dict(inputs=dict(clk=clk, **pins), expect=state))

    def reset(prior):
        model = Ledger()
        emit(blank, prior, model.observe({})[1])
        return model

    model = reset(dict.fromkeys(outputs))
    for mode in ("full", "blocked", "gaps"):
        streams = frames(mark, mode == "gaps")
        admitted, delivered, observed, sums = [], [], [], []
        gap = 0
        for tick in range(128):
            take = int(mode == "full" or (mode == "blocked" and tick >= 20)
                       or (mode == "gaps" and tick % 11 not in (3, 4, 5, 6)))
            offers = {lane: stream[0] for lane, stream in enumerate(streams)
                      if stream and not (lane == 0 and tick < gap)}
            pins = dict(rst=0, take=take, side=(tick*31 + 29) % 256,
                        samples=sum(v << (lane*width) for lane, (v, _) in offers.items()),
                        valid=sum(1 << lane for lane in offers),
                        last=sum(tail << lane for lane, (_, tail) in offers.items()))
            before, after = model.advance(offers, take, pins["side"])
            emit(pins, before, after)
            for lane in offers:
                if before["ready"] & (1 << lane):
                    streams[lane].popleft()
                    admitted.append(tick)
                    if mode == "gaps" and lane == 0 and len(streams[lane]) == 7:
                        gap = tick + 3
            if take and before["active"]:
                delivered.append(tick)
                observed.append((before["word"], before["final_item"]))
                if before["final_item"]:
                    sums.append(before["frame_sum"])
            if len(delivered) == 16:
                break
        require(len(admitted) == len(delivered) == 16 and not any(streams)
                and not model.queue and not model.held, (mode, admitted, delivered))
        # When both lanes continuously offer groups the original frame order
        # alternates, even if the winning producer pauses inside a group.
        lanes = frames(mark, mode == "gaps")
        wanted, totals = [], []
        while any(lanes):
            for items in lanes:
                total = 0
                while True:
                    value, tail = items.popleft()
                    wanted.append((value, tail))
                    total = (total + value) % 256
                    if tail:
                        break
                totals.append(total)
        require(observed == wanted and sums == totals, (mode, observed, sums))
        if mode == "full":
            require(delivered == list(range(1, 17)), delivered)
        if mode == "blocked":
            require(sum(t < 20 for t in admitted) == 5 and delivered[0] == 20, admitted)
        history[mode] = dict(accepted=admitted, retired=delivered, sums=sums)
        model = reset(model.observe({})[1])

    # Cancel pending non-terminal words at both sides of the arbiter.
    offers = {0: (1, 0), 1: (2, 0)}
    before, after = model.advance(offers, 0, 17)
    emit(dict(blank, rst=0, samples=(2 << width) | 1, valid=3, side=17), before, after)
    require(model.held and model.queue, "expected two outstanding items")
    model = reset(model.observe({})[1])
    before, after = model.advance({}, 1, 0)
    emit(dict(blank, rst=0, take=1), before, after)
    return rows, history
