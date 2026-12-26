"""Pin the first observable difference of real CSR and trap control mutations."""
from ..mcu.faults import Fault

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
