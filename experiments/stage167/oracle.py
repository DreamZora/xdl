"""Independent transaction and event oracle. All times are input clock ticks."""

from collections import Counter

from experiments.stage78lang import require
from experiments.stage151.fabric.oracle import Endpoint, Window, Op, named, pins
from experiments.stage166.oracle import BASES, ports

INPUTS, OUTPUTS = ports(3, True)
INPUTS.update(clk=1, s2_clk=1, s2_rst=1)
OUTPUTS.update(s2_dispatched=1, s2_waiting=1, s2_returning=1)


def calendar(host, device, short):
    """Present stable pins before each scheduled edge, even on a simultaneous edge."""
    commands = {
        host: dict(m0_arvalid=1, m0_araddr=0x1004, m1_arvalid=1, m1_araddr=0x4004),
        20: dict(s2_errors=0xA5),
        30: dict(m1_awvalid=1, m1_awaddr=0x8000, m1_awprot=7),
        30 + host: dict(m1_wvalid=1, m1_wdata=0xFEDCBA5E, m1_wstrb=1),
        50: dict(m0_arvalid=1, m0_araddr=0x4004),
        70: dict(m0_arvalid=1, m0_araddr=0x800C),
        170: dict(m1_arvalid=1, m1_araddr=0x800C, m1_arprot=3),
        260: dict(m1_arvalid=1, m1_araddr=0x8000),
        340: dict(m1_arvalid=1, m1_araddr=0x801C),
        700: dict(m1_arvalid=1, m1_araddr=0x8004),
    }
    for tick, word in ((440 - host, 0x655), (490, 0x712), (600, 0xB53)):
        commands[tick] = dict(m1_awvalid=1, m1_awaddr=0x8000,
                              m1_wvalid=1, m1_wdata=word, m1_wstrb=3)
    # Exercise both toggle phases repeatedly at different offsets between clocks.
    for n in range(8):
        tick = 780 + 80*n + (n % 3)*host
        if n % 2:
            commands[tick] = dict(m1_arvalid=1, m1_araddr=0x8000, m1_arprot=n)
        else:
            commands[tick] = dict(m1_wvalid=1, m1_wdata=0xA7F00305 + 97*n, m1_wstrb=1+n)
            commands[tick + host] = dict(m1_awvalid=1, m1_awaddr=0x8000, m1_awprot=n)

    if short:
        commands = {host: commands[host] | dict(m1_araddr=0x8004)}
    for t in range(51 if short else 1431):
        a = t % host == 0 and not (190 <= t < 225 or 600 + 3*host <= t < 660)
        b = t % device == 0 and (short or not (30 <= t < 70 or 530 <= t < 560))
        if not (a or b):
            continue
        reset = int(t == 0 or 440 <= t <= 450 or 550 <= t <= 560 or 660 <= t <= 670)
        values = dict.fromkeys(INPUTS, 0)
        values.update(rst=reset, s2_rst=reset, m0_bready=1, m0_rready=1,
                      m1_bready=int(not 30 <= t < 155), m1_rready=int(not 170 <= t < 255),
                      s0_ready=1, s1_ready=1, s2_ready=int(not (70 <= t < 100 or 490 <= t <= 560)),
                      s0_version=49, s1_version=50, s2_version=51)
        values.update(commands.get(t, {}))
        yield t, values | dict(clk=int(a), s2_clk=int(b))


class Model:
    """One outstanding call. Only count later destination edges, not sender time."""

    def __init__(self):
        self.clients = [Endpoint(), Endpoint()]
        self.banks = [Window(b, 0) for b in BASES]
        self.in_flight = False
        self.request = self.reply = None
        self.host_edges = self.device_edges = 0

    def sample(self, p):
        result = {}
        jobs = [c.active for c in self.clients]
        for m, client in enumerate(self.clients):
            result.update(named(f"m{m}_", client.sample()))
        for i, bank in enumerate(self.banks):
            key = f"s{i}_"
            owners = jobs if i != 2 else [None, self.request if self.device_edges >= 3 else None]
            result.update(named(key, bank.sample(owners, pins(p, key))))
        selected = self.banks[2].candidates(jobs)
        return result | dict(s2_dispatched=int(bool(selected) and not self.in_flight),
                             s2_waiting=int(self.in_flight),
                             s2_returning=int(self.reply is not None and self.host_edges >= 3))

    def advance(self, p, old):
        # On simultaneous edges a new write cannot be observed by the other
        # side until the *next* receiving edge. Snapshot both directions.
        dispatched = self.clients[1].active if old["s2_dispatched"] else None
        reply = self.reply if old["s2_returning"] else None
        if p["clk"]:
            if p["rst"]:
                self.clients = [Endpoint(), Endpoint()]
                self.banks[:2] = [Window(b, 0) for b in BASES[:2]]
                self.in_flight = False
            else:
                replies = [None, reply]
                for i in range(2):
                    key = f"s{i}_"
                    bank = pins(old, key)
                    done = self.banks[i].advance(bank, pins(p, key))
                    if done:
                        require(replies[bank["owner"]] is None, "double execution")
                        replies[bank["owner"]] = done
                for m, client in enumerate(self.clients):
                    client.advance(pins(p, f"m{m}_"), replies[m], BASES if m else BASES[:2])
                if self.reply is not None:
                    self.host_edges += 1
                if reply:
                    self.reply = None
                    self.in_flight = False
        if p["s2_clk"]:
            if p["s2_rst"]:
                self.banks[2] = Window(BASES[2], 0)
                self.request = self.reply = None
            else:
                if self.request is not None:
                    self.device_edges += 1
                done = self.banks[2].advance(pins(old, "s2_"), pins(p, "s2_"))
                if done:
                    require(self.reply is None, "two replies in one slot")
                    self.request = None
                    self.reply, self.host_edges = done, 0
        if p["clk"] and dispatched and not p["rst"]:
            require(isinstance(dispatched, Op) and self.request is None, "double dispatch")
            self.in_flight = True
            self.request, self.device_edges = dispatched, 0


def suite(host, device, *, short=False):
    rows = []
    model = Model()
    for t, p in calendar(host, device, short):
        before = model.sample(p)
        rows.append((t, p | dict(clk=0, s2_clk=0), before if t else None))
        model.advance(p, before)
        rows.append((t, p, model.sample(p)))
    require(not model.in_flight and all(not c.channels for c in model.clients), "undrained")
    return rows


def audit(rows, host, device):
    """Rebuild a ticket ledger only from actual handshakes, not from simulated state."""
    live = [None, None]
    tickets = []
    counts = Counter()
    for n in range(1, len(rows), 2):
        t, p, _ = rows[n]
        _, _, old = rows[n-1]
        if p["rst"]:
            if p["clk"]:
                for ticket in live:
                    if ticket is not None:
                        if "returned" in ticket:
                            result = "completed_before_reset"
                        elif "dispatched" in ticket:
                            result = "unresolved"
                        else:
                            result = "cancelled"
                        ticket.update(reset=t, outcome=result)
                live = [None, None]
            continue
        if p["clk"] and p["s2_clk"]:
            counts["simultaneous"] += 1
        if p["clk"]:
            for m in range(2):
                inputs, outputs = pins(p, f"m{m}_"), pins(old, f"m{m}_")
                for key in ("aw", "w", "ar"):
                    if inputs[key+"valid"] and outputs[key+"ready"]:
                        if live[m] is None:
                            live[m] = {"master": m}
                            tickets.append(live[m])
                        ticket = live[m]
                        require(key not in ticket, (t, "duplicate acceptance"))
                        ticket[key] = t
                        if key != "w":
                            ticket["address"] = hex(inputs[key+"addr"])
                        if key == "ar" or {"aw", "w"} <= ticket.keys():
                            ticket["accepted"] = t
                for key in ("r", "b"):
                    if not outputs[key+"valid"]:
                        continue
                    ticket = live[m]
                    require(ticket and "accepted" in ticket, (t, m, "orphan reply"))
                    if not inputs[key+"ready"]:
                        counts[key+"_blocked"] += 1
                        continue
                    ticket.update(delivered=t, outcome="delivered", code=outputs[key+"resp"])
                    if key == "r":
                        ticket["value"] = outputs["rdata"]
                    if ticket["code"] == 3:
                        require("executed" not in ticket, "denied access reached target")
                    else:
                        require("executed" in ticket, (t, m, "reply without execution"))
                    live[m] = None
            if old["s2_dispatched"]:
                require(live[1] and "dispatched" not in live[1], (t, "duplicate dispatch"))
                live[1]["dispatched"] = t
            if old["s2_returning"]:
                require(live[1] and "executed" in live[1] and "returned" not in live[1],
                        (t, "unexpected response"))
                live[1]["returned"] = t
        for i in range(3):
            if not p["s2_clk" if i == 2 else "clk"]:
                continue
            b = pins(old, f"s{i}_")
            if b["req"] and not b["ack"]:
                counts["stalled"] += 1
            if b["ack"]:
                ticket = live[b["owner"]]
                require(ticket and "executed" not in ticket
                        and ticket["address"] == hex(b["addr"]), (t, "unexpected execution"))
                ticket.update(executed=t, target=i)
                if b["wr"]:
                    ticket["write"] = b["wdata"]
                if i == 2:
                    require(ticket["master"] == 1 and "dispatched" in ticket, ticket)
    require(not any(live), live)
    require(all(counts[k] for k in ("r_blocked", "b_blocked", "stalled", "simultaneous")), counts)
    for m, a in enumerate(tickets[:2]):
        require((a["master"], a["accepted"], a["executed"], a["delivered"], a["value"])
                == (m, host, 3*host, 4*host, 49+m), a)
    stopped = next(a for a in tickets if a["accepted"] == 50)
    require(stopped["value"] == 50 and stopped["delivered"] == 50 + 3*host < 70, stopped)
    lost = [a for a in tickets if "reset" in a]
    require([(a["outcome"], "executed" in a) for a in lost] ==
            [("cancelled", False), ("unresolved", False), ("unresolved", True)], lost)
    for a in tickets:
        if a.get("target") == 2 and "delivered" in a:
            require(a["accepted"] < a["dispatched"] < a["executed"]
                    < a["returned"] < a["delivered"], a)
            if a["accepted"] >= 260:
                latency = a["delivered"] - a["accepted"]
                require(latency <= 16*max(host, device), a)
                counts["longest_unstalled_ticks"] = max(latency, counts["longest_unstalled_ticks"])
    return dict(periods=[host, device], events=len(rows), counts=dict(counts), tickets=tickets)
