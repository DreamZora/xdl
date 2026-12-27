"""Edit a staged project and require the specified first differing observable bit."""
import subprocess

from ..stage5.runner import edit
from ..stage7d.measure import digest
from .generate import TOP


# poll_retry. Includes a first difference before the edge, on the second RAM half.
FAULTS = {
    "read_decode": (TOP, "let cfg_read = slice(bridge.araddr, 31, 4) == 512",
                    "let cfg_read = slice(bridge.araddr, 31, 4) == 513",
                    64, "after", "cfg_arvalid", 1, 0),
    "ignore_error": (TOP, "inject = inject", "inject = 0", 2467, "after", "d_bresp", 2, 0),
    "early_done": (TOP, "drive done = dma.done", "drive done = dma.done | shared.d_bvalid",
                   2467, "after", "done", 0, 1),
    "tail": ("ConvDma", "at_end ? plan.mask : 15", "at_end ? 15 : 15",
             5550, "after", "d_wstrb", 7, 15),
    "uart": (TOP, "drive tx = uart.tx", "drive tx = 1", 5812, "after", "tx", 0, 1),
    "repeat": (TOP, "base = control.base,", "base = control.base & 4294965247,",
               5909, "after", "d_araddr", 0x80004840, 0x80004040),
    "short_scan": (TOP, "scan_addr = scan_addr,", "scan_addr = scan_addr & 511,",
                   9958, "before", "probe_ram", 1377691570, 1),
}


def run(work, compiler, case):
    if case.profile != "poll_retry":
        raise ValueError("expected poll_retry")
    records = {}
    for name, (unit, old, new, n, side, key, want, got) in FAULTS.items():
        path = work/(unit+".xdl")
        original = path.read_text()
        try:
            path.write_text(edit(original, old, new))
            command = [compiler, *case.args, "--sim", "vectors.jsonl"]
            proc = subprocess.run(command, cwd=work, text=True, timeout=60,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            marker = f"E_MISMATCH: sample {n} phase={side} signal={key} expected={want} actual={got}"
            if (proc.returncode != 1 or marker+" " not in proc.stderr
                    or not proc.stderr.startswith(TOP+".xdl:") or len(proc.stderr.splitlines()) != 1):
                raise ValueError(f"{name}: expected {marker}, got {proc.stderr[:300]}")
            records[name] = dict(file=path.name, line=original[:original.index(old)].count("\n")+1,
                                 sha256=digest(path), sample=n, phase=side, signal=key,
                                 expected=want, actual=got, diagnostic=proc.stderr.strip())
        finally:
            path.write_text(original)
    return records
