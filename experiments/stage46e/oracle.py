"""Compose two ordinal-count models. All input calendars precede the first DUT run."""
from collections import Counter

from ..rtl_map.audit import require
from ..stage8c import Design
from ..stage8c.oracle import Crossing


class Calendar:
    def __init__(self, case):
        self.case = case
        self.data = Crossing(Design("AsyncFifo", case.width, case.depth))
        self.events = Crossing(Design("EventBridge", 1, 1))
        self.history = []
        self.totals = Counter()
        self.edges = self.accum = self.count = self.epoch = 0
        self.pins = dict.fromkeys(case.inputs, 0)

    def add(self, **updates):
        c = self.case
        a, b = c.clocks
        levels = self.pins | updates
        rising = [levels[k] and not self.pins[k] for k in (a, b)]
        self.pins = levels
        tx, rx = levels[a], levels[b]
        reset = not levels["rst_n"]
        up = self.edges >= c.guard + 2
        held = self.data.outputs()
        value = levels["pattern" if c.reverse else "sample"]
        request = levels["request"] if c.reverse else levels["offer"] and up
        consume = levels["apply"] and up if c.reverse else levels["take"]
        event = levels["button"] if c.reverse else levels["alarm"] and up
        sent = self.data.totals["delivered"]
        taken = self.events.totals["delivered"]
        # The 8c reference takes falling-edge destination levels. Complement
        # that input so that both external clocks here are rising-edge.
        _, fifo = self.data.step(clk_src=tx, clk_dst=1-rx, rst_n=int(not reset),
                                 valid_in=request, data_in=value, ready_out=consume)
        _, bridge = self.events.step(clk_src=rx if c.reverse else tx, clk_dst=1-(tx if c.reverse else rx),
                                     rst_n=int(not reset), valid_in=event, ready_out=levels["ack"])
        if reset:
            self.edges = self.accum = self.count = 0
        else:
            self.edges += rising[c.reverse]
            if self.data.totals["delivered"] > sent:
                data = held["data_out"]
                self.accum = data if c.reverse else (self.accum+data) % (1 << c.width)
            if self.events.totals["delivered"] > taken:
                self.count = (self.count+1) % 256
            self.totals["joint_delivery"] += int(self.data.totals["delivered"] > sent and
                                                  self.events.totals["delivered"] > taken)
            self.totals["held_for_start"] += int(c.reverse and not up and held["valid_out"]
                                                 and rising[1] and levels["apply"])
        up = int(self.edges >= c.guard + 2)
        if c.reverse:
            outputs = dict(active=up, ready=fifo["ready_in"], button_ready=bridge["ready_in"],
                           available=up & fifo["valid_out"], next_pattern=fifo["data_out"] if up else 0,
                           pending=bridge["valid_out"], lamps=self.accum, presses=self.count)
        else:
            outputs = dict(active=up, ready=up & fifo["ready_in"], alarm_ready=up & bridge["ready_in"],
                           available=fifo["valid_out"], reading=fifo["data_out"],
                           pending=bridge["valid_out"], total=self.accum, alarms=self.count)
        self.history.append((levels, outputs))
        return outputs

    def restart(self, simultaneous=False):
        a, b = self.case.clocks
        self.epoch += 1
        state = self.add(**{a: int(simultaneous), b: int(simultaneous)}, rst_n=0)
        require(not any(state.values()), "reset failed to clear visible state")
        self.add(**(dict.fromkeys(self.case.inputs, 0) | dict(rst_n=1)))

    def tick(self, src, dst, request=0, event=0, take=0, ack=0):
        c = self.case
        a, b = c.clocks
        value = (self.epoch*97 + self.data.pushed*37) % (1 << c.width)
        if c.reverse:
            self.add(request=int(request), pattern=value, button=int(event), apply=int(take), ack=int(ack))
        else:
            self.add(offer=int(request), sample=value, alarm=int(event), take=int(take), ack=int(ack))
        if src or dst:
            self.add(**{a: int(src), b: int(dst)})
            self.add(**{a: 0, b: 0})

    def repeat(self, n, *args):
        for _ in range(n):
            self.tick(*args)

    def run(self):
        self.restart()
        self.tick(1, 1, 1, 1)
        self.restart()  # interrupted release
        self.repeat(12, 1, 0, 1, 1)
        require(not self.data.pushed and not self.events.pushed, "early startup with stopped peer")
        self.restart()
        self.repeat(12, 0, 1, 1, 1)
        require(not self.data.pushed and not self.events.pushed, "stopped source")
        self.restart()
        if self.case.reverse:
            self.repeat(9, 1, 1, 1, 0, 1)
            require(self.totals["held_for_start"] == 2 and not self.data.popped,
                    "destination guard did not hold the prefetched pattern")
            self.tick(1, 1, 1, 0, 1)
            require(self.data.popped == 1, "missed first permitted edge")
        else:
            self.repeat(5, 1, 1, 1, 1)
            require(not self.data.pushed and not self.events.pushed, "source opened before guard")
            self.tick(1, 1, 1, 1)
            require(self.data.pushed == self.events.pushed == 1, "missed first guarded offer")
        self.restart()
        self.repeat(10, 1, 1)
        self.tick(1, 1, 1, 1)
        require(self.data.pushed == self.events.pushed == 1, "missing first transfer")
        self.restart(simultaneous=True)  # cancel both before the peer can see them
        self.repeat(10, 1, 1)
        self.repeat(32, 1, 1, 1, 1)
        require(len(self.data.queued) == self.case.depth and self.events.outputs()["valid_out"]
                and self.data.outputs()["valid_out"], "missing visible blocked transfers")
        self.restart()  # both clocks stopped, visible transactions still pending
        self.repeat(10, 1, 1)
        self.repeat(self.case.depth, 1, 0, 1)
        self.repeat(self.case.depth+2, 0, 1, 0, 0, 1)
        require(not self.data.queued and not self.data.outputs()["ready_in"], "early FIFO credit")
        self.tick(1, 0)
        require(not self.data.outputs()["ready_in"], "credit returned one edge early")
        self.tick(1, 0)
        require(self.data.outputs()["ready_in"], "missing second-edge credit")
        self.restart()
        for period_a, period_b, offset in ((2, 5, 0), (5, 2, 1), (3, 3, 0)):
            data_goal, event_goal = self.data.pushed+512, self.events.pushed+96
            for t in range(20000):
                self.tick(t % period_a == 0, t % period_b == offset,
                          self.data.pushed < data_goal, self.events.pushed < event_goal,
                          t % 41 < 25, t % 23 < 12)
                if self.data.popped == data_goal and self.events.popped == event_goal:
                    break
            else:
                raise ValueError("stream failed to drain")
            self.repeat(10, 1, 1, 0, 0, 1, 1)
            require(self.data.popped == data_goal and self.events.popped == event_goal
                    and not self.data.queued and not self.events.queued, "unexpected transfer")
        for channel in (self.data, self.events):
            t = channel.totals
            require(t["accepted"] == t["cancelled"]+t["delivered"], "lost token")
        return self.history, dict(events=len(self.history), fifo=dict(self.data.totals),
                                  bridge=dict(self.events.totals), application=dict(self.totals))
