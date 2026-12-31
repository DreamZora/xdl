"""Two independent dual-clock consumers of std.crossing."""
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
STD = Path("stdlib/std")
FILES = [STD/f"{name}.xum" for name in ("crossing", "XResetReady", "XEventBridge", "XAsyncFifo")]
BIND = ["--library", "std.crossing=stdlib/std/crossing.xum"]


@dataclass(frozen=True)
class Case:
    top: str
    width: int
    depth: int
    guard: int
    domains: tuple
    channels: tuple
    inputs: dict
    outputs: dict

    @property
    def name(self):
        return self.top

    @property
    def reverse(self):
        return self.top == "LampBank"

    @property
    def clocks(self):
        return tuple(d+"_clk" for d in self.domains)


SENSOR = Case("SensorHub", 12, 4, 3, ("sensor", "host"), ("log", "alerts"),
              dict(sensor_clk=1, host_clk=1, rst_n=1, offer=1, sample=12, alarm=1, take=1, ack=1),
              dict(active=1, ready=1, alarm_ready=1, available=1, reading=12, pending=1,
                   total=12, alarms=8))
PANEL = Case("LampBank", 8, 2, 7, ("bus", "panel"), ("commands", "presses_in"),
             dict(bus_clk=1, panel_clk=1, rst_n=1, request=1, pattern=8, ack=1, button=1, apply=1),
             dict(active=1, ready=1, button_ready=1, available=1, next_pattern=8, pending=1,
                  lamps=8, presses=8))
CASES = (SENSOR, PANEL)
