"""Independent fixture expectations for native Xumi package use and external EDA."""
from dataclasses import dataclass
from pathlib import Path
from shutil import copytree

from .. import stage54bind as bank
from ..stage54bind.trials import edit
from ..stage54local import __main__ as loom
from ..stage54other import __main__ as xc7

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


@dataclass(frozen=True)
class Case:
    top: Path
    packages: tuple[Path, ...]
    device: str
    models: tuple[Path, ...]
    fault: str = ""

    def arguments(self):
        return [arg for directory in self.packages for arg in ("--extension", directory)]

    def vectors(self):
        """Stimulus and full logical traces, independent of model pin tables."""
        if self.top.stem == "Bank":
            stimuli = bank.stimuli()
            return stimuli, bank.predict(stimuli)
        if self.top.stem == "Braid":
            stimuli = [loom.inputs(i) for i in range(512)]
            expected = [{"y": loom.expected(**v)} for v in stimuli]
        else:
            stimuli = [v["inputs"] for v in xc7.VECTORS]
            expected = [v["expect"] for v in xc7.VECTORS]
        return stimuli, [dict(sample=i, before=None, after=value)
                         for i, value in enumerate(expected, 1)]


def fixtures(work, ice, xilinx, *, loom_package=loom.PACKAGE):
    direct = copytree(bank.ICE, work / "direct enable")
    edit(direct / "package.toml", "enable | rst", "enable")
    crossed = copytree(loom_package, work / "data swap")
    for a, b in (("P =", "TEMP ="), ("Q =", "P ="), ("TEMP =", "Q =")):
        edit(crossed / "package.toml", a, b)
    double = work / "paired swap"
    xc7.swap(double, [(1, 2), (4, 5)])

    reg = bank.EXAMPLE / "Bank.xum"
    weave = loom.EXAMPLE / "Braid.xum"
    select = ROOT / xc7.TOP
    shared = (bank.LOCAL, bank.ICE)
    return {
        "local": Case(reg, shared, "lab", (bank.LOCAL / "LabReg.v", bank.LOCAL / "LabGate.v")),
        "ice": Case(reg, shared, "ice40", (ice,)),
        "loom": Case(weave, (loom_package,), "loom4", (loom_package / "LaneSwitch.v",)),
        "xc7": Case(select, (ROOT / xc7.PACKAGE,), "xc7", (xilinx,)),
        "direct": Case(reg, (bank.LOCAL, direct), "ice40", (ice,), "direct"),
        "crossed": Case(weave, (crossed,), "loom4", (crossed / "LaneSwitch.v",), "crossed"),
        "double": Case(select, (double,), "xc7", (xilinx,), "double"),
    }
