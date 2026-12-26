"""Pin the first observable difference of real CSR and trap control mutations."""
from hashlib import sha256
import json
from tempfile import TemporaryDirectory
from pathlib import Path

from ..mcu.faults import Fault, _check
from ..mcu.replay import command
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..syntax.verify_rtl import run
from . import generate

CASES = {
    "MachineCsr": {
        "read_x0": Fault("access & read_intent", "access", 3, "csr_read", 0, 1, "before"),
        "zero_value": Fault("replace | (source != 0)", "replace | (src != 0)",
                            25, "csr_write", 0, 1, "before"),
        "entry_priority": Fault("commit & !enter & valid", "commit & valid",
                                4, "csr_read", 0, 1, "before"),
        "restore_mie": Fault("(commit & returning) ? mpie", "(commit & returning) ? mie",
                             6, "mstatus", 0x1888, 0x1880),
    },
    "MachineCore32": {
        "false_retirement": Fault("drive retire = wb", "drive retire = wb | entering",
                                  23, "retire", 0, 1),
        "wrong_vector": Fault("entering ? csr.mtvec", "entering ? (csr.mtvec +% 4)",
                              24, "addr", 16, 20),
        "skip_resume": Fault("csr.is_mret ? csr.mepc", "csr.is_mret ? (csr.mepc +% 4)",
                             33, "next_pc", 28, 32),
        "aligned_mtval": Fault("fetch_wait ? ip : alu.y", "fetch_wait ? ip : (alu.y & 4294967292)",
                               67, "mtval", 7, 4),
        "store_as_load": Fault("store ? 7 : 5", "store ? 5 : 5", 110, "mcause", 7, 5),
    },
}


def aligned_fault(work, binaries, ports, rows, info):
    """Corrupt one address in a separate MCU tree and trace the first difference."""
    fault = Fault("fetch_wait ? ip : alu.y", "fetch_wait ? ip : (alu.y & 4294967292)",
                  1856, "mtval", 0x40000003, 0x40000000)
    _, post, event = rows[fault.sample-1]
    pc = event["pc"]
    if not event["trap"] or pc != 0x800000c0 or post["mcause"] != 5:
        raise ValueError("expected the first AXI read fault")
    _, _, request = rows[1853-1]
    _, _, response = rows[1855-1]
    if not (request["m0_arvalid"] and request["m0_arready"] and not request["m0_arprot"]
            and request["m0_araddr"] == fault.actual and response["m0_rvalid"]
            and response["m0_rready"] and response["m0_rresp"] == 3):
        raise ValueError("missing aligned AR or DECERR preceding trap")
    elf = work / "firmware/traps.elf"
    if sha256(elf.read_bytes()).hexdigest() != info["elf_sha256"]:
        raise ValueError("firmware changed before fault injection")
    listing = run(work, "llvm-objdump", "-d", "--no-show-raw-insn", "-M", "no-aliases", elf)
    line, = [s for s in listing.splitlines() if s.strip().startswith(f"{pc:x}:")]
    insn = " ".join(line.split(":", 1)[1].split())
    if insn.split()[0] != "lb":
        raise ValueError(f"expected LB at {pc:#x}, got {insn}")

    with TemporaryDirectory(dir=work) as tmp:
        folder = Path(tmp)
        generate.materialize(folder, "traps")
        source = folder / "MachineCore32.xdl"
        source.write_text(edit(source.read_text(), fault.old, fault.new))
        cmd = [binaries["interpreter"], *command(folder, ports.name)]
        mapping = json.loads(success(invoke(folder, cmd, "--emit", "map")))
        path = "Mcu.soc.core.cpu"
        core = mapping["definitions"][mapping["paths"][path]]
        driver = core["signals"]["pending_value"]["drivers"]["next"]
        if (core["source"] != source.name or
                fault.new not in source.read_text().splitlines()[driver["source"]["line"]-1]):
            raise ValueError("fault no longer resolves to the next-state expression")
        _check(folder, ports, binaries, rows, fault)
    return dict(pc=pc, instruction=insn, elf_sha256=info["elf_sha256"],
                ar_at=1853, address=request["m0_araddr"], r_at=1855, response=response["m0_rresp"],
                sample=fault.sample, phase=fault.phase, pin=fault.pin, expected=fault.expected,
                actual=fault.actual, instance=path, signal="pending_value", source=source.name,
                locations={k: driver[k] for k in ("source", "sv", "v")})
