"""Generate host accessors. Side effects are explicit in the method names."""
from . import Map


def _constants(r):
    yield "OFFSET", r.offset
    yield "MASK", r.mask
    if r.access != "ro":
        yield "RESET", r.reset


def _read(r):
    return ("take_" if r.access == "rc" else "read_") + r.name


def _write(r):
    return ("clear_" if r.access == "w1c" else "write_") + r.name


def header(table: Map) -> str:
    guard = f"XUMI_{table.module.upper()}_H"
    parts = [f"#ifndef {guard}\n#define {guard}\n#include <stdint.h>\n",
             "/* Pass the aligned base of a 32-bit MMIO region. Offsets are bytes. */"]
    for r in table.registers:
        key = f"{table.module}_{r.name}".upper()
        parts.append(f"\n/* {r.access}, {r.width} bits */")
        for suffix, n in _constants(r):
            parts.append(f"#define {key}_{suffix} UINT32_C(0x{n:08x})")
        word = f"base[{key}_OFFSET / 4]"
        parts.append(f"static inline uint32_t {table.module}_{_read(r)}(volatile uint32_t *base) {{\n"
                     f"    return {word} & {key}_MASK;\n}}")
        if r.writable:
            parts.append(f"static inline void {table.module}_{_write(r)}(volatile uint32_t *base, "
                         f"uint32_t value) {{\n    {word} = value & {key}_MASK;\n}}")
    return "\n".join(parts) + f"\n\n#endif /* {guard} */\n"


def rust(table: Map) -> str:
    parts = ["// Byte offsets from an aligned 32-bit MMIO base."]
    safety = ("/// # Safety\n"
              "/// The caller must provide an aligned, accessible MMIO register at this offset.")
    for r in table.registers:
        key = r.name.upper()
        parts.append(f"\n// {r.access}, {r.width} bits")
        for suffix, n in _constants(r):
            parts.append(f"pub const {key}_{suffix}: u32 = 0x{n:08x};")
        address = f"base.wrapping_add(({key}_OFFSET / 4) as usize)"
        parts.append(f"{safety}\npub unsafe fn {_read(r)}(base: *mut u32) -> u32 {{\n"
                     f"    unsafe {{ {address}.read_volatile() & {key}_MASK }}\n}}")
        if r.writable:
            parts.append(f"{safety}\npub unsafe fn {_write(r)}(base: *mut u32, value: u32) {{\n"
                         f"    unsafe {{ {address}.write_volatile(value & {key}_MASK) }}\n}}")
    return "\n".join(parts) + "\n"


def manual(table: Map) -> str:
    lines = [f"# {table.module}", "",
             "32-bit little-endian words. Offsets are bytes. Only the low bits indicated by the mask are active.",
             "A completed access samples the old value. Writes to RO or RC and unknown addresses return an error.",
             "Hardware set inputs take priority over a clear. Synchronous reset overrides both.",
             "Use take for read-to-clear and clear for write-one-to-clear. Do not read/modify/write a W1C word.",
             "", "| Offset | Name | Bits | Access | Mask | Reset | Hardware input |",
             "| ---: | --- | ---: | --- | ---: | ---: | --- |"]
    for r in table.registers:
        reset = "—" if r.access == "ro" else f"0x{r.reset:08x}"
        pin = {"ro": f"hw_{r.name}", "rw": "—"}.get(r.access, f"set_{r.name}")
        lines.append(f"| 0x{r.offset:08x} | {r.name} | {r.width} | {r.access.upper()} | "
                     f"0x{r.mask:08x} | {reset} | {pin} |")
    return "\n".join(lines) + "\n"
