"""Edit a leaf and a public input in a temporary project, then undo both."""
import json
import re
import subprocess

from ...mcu.audit import _equal
from ...rv32.__main__ import run
from ...stage5.runner import edit
from .evidence import MESSAGE, capture, inspect
from .project import ARGS, ROOTS


def project_edits(compiler, work, mode, rom, baseline):
    tx = work/"packages/link/soc/link/uart_tx.xum"
    dev = work/"packages/devices/soc/devices/board_io.xum"
    ctl = work/"packages/fabric/soc/fabric/dma_control.xum"
    before = {file: file.read_text() for file in (tx, dev, ctl)}

    def sources():
        return json.loads(run(work, compiler, *ROOTS, "--emit", "source-graph"))

    def emit(kind):
        return run(work, compiler, *ARGS, "--emit", kind)

    def compare_sources(*changed):
        files = {item["path"]: item for item in sources()["files"]}
        _equal("unchanged file set", set(files), set(source_index))
        _equal("changed files", {p for p in files if files[p] != source_index[p]},
               {str(file.relative_to(work)) for file in changed})

    original = sources()
    source_index = {item["path"]: item for item in original["files"]}
    old_v, old_map = emit("v"), emit("map")

    # User-selected line code. The MMIO byte stream must remain unencoded.
    tx.write_text(edit(before[tx], "data_in = data_in,", "data_in = data_in ^ 90,"))
    compare_sources(tx)
    encoded = capture(compiler, work)
    inspect(encoded, mode, rom, mask=0x5a)
    if encoded.external == baseline.external:
        raise ValueError("selecting a new line code did not change any pins")
    tx.write_text(before[tx])

    # Upgrade only the provider first. A stale caller must fail at its binding.
    dev.write_text(re.sub(r"\btx_ready\b", "tx_space", before[dev]))
    proc = subprocess.run([compiler, *ARGS, "--emit", "v"], cwd=work,
                          capture_output=True, text=True, timeout=30)
    error = proc.stderr.strip()
    if (proc.returncode != 1 or proc.stdout or "E_PORT" not in error
            or "tx_ready" not in error or "station.machine.control.peripheral" not in error
            or not error.startswith(str(ctl.relative_to(work)) + ":")):
        raise ValueError(f"expected failing board input binding: {error}")
    ctl.write_text(edit(before[ctl], "tx_ready = tx_ready", "tx_space = tx_ready"))
    compare_sources(dev, ctl)
    if capture(compiler, work) != baseline:
        raise ValueError("cross-package rename changed behavior")

    # Keep pin widths and handshakes intact but invert one payload bit.
    dev.write_text(edit(dev.read_text(), "drive payload = slice(word, 7, 0)",
                        "drive payload = slice(word, 7, 0) ^ 1"))
    mutated = capture(compiler, work)
    try:
        inspect(mutated, mode, rom)
    except ValueError as exc:
        first = str(exc)
        if "TX payload" not in first:
            raise
    else:
        raise ValueError("missed corrupted payload")
    mapping = json.loads(emit("map"))
    unit = mapping["definitions"][mapping["paths"]["station.machine.control.peripheral"]]
    driver = unit["signals"]["payload"]["drivers"]["drive"]
    _equal("payload path", unit["source"], str(dev.relative_to(work)))
    line = driver["source"]["line"]
    _equal("payload driver", dev.read_text().splitlines()[line-1].strip(),
           "drive payload = slice(word, 7, 0) ^ 1")
    if "payload" not in emit("v").splitlines()[driver["v"]["line"]-1]:
        raise ValueError("stale UART mapping")

    for file, text in before.items():
        file.write_text(text)
    if sources() != original or emit("v") != old_v or emit("map") != old_map:
        raise ValueError("stale source graph, mapping or Verilog after undo")
    if capture(compiler, work) != baseline:
        raise ValueError("rollback did not restore the original execution")
    return dict(encoded_hex=bytes(b ^ 0x5a for b in MESSAGE).hex(), changed_files=[1, 2],
                stale_binding=error, payload_error=first, driver=unit["source"], xumi_line=line,
                verilog_line=driver["v"]["line"], rollback=["source-graph", "map", "v", "trace"])
