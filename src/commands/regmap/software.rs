//! Share the layout and side-effect names across both volatile APIs and the manual.
use super::{Access, Table};
use std::fmt::Write;
use std::{fs, io, path::Path};

const SAFETY: &str = "/// # Safety
/// The caller must provide an aligned, accessible MMIO register at this offset.";

pub(super) fn write(table: &Table, dir: &Path) -> io::Result<()> {
    let module = &table.module;
    let guard = format!("XUMI_{}_H", module.to_ascii_uppercase());
    let mut header = format!(
        "#ifndef {guard}
#define {guard}
#include <stdint.h>

/* Pass the aligned base of a 32-bit MMIO region. Offsets are bytes. */
"
    );
    let mut rust = String::from("// Byte offsets from an aligned 32-bit MMIO base.\n");
    let mut manual = format!(
        "# {module}

32-bit little-endian words. Offsets are bytes. Only the low bits indicated by the mask are active.
A completed access samples the old value. Writes to RO or RC and unknown addresses return an error.
Hardware set inputs take priority over a clear. Synchronous reset overrides both.
Use take for read-to-clear and clear for write-one-to-clear. Do not read/modify/write a W1C word.

| Offset | Name | Bits | Access | Mask | Reset | Hardware input |
| ---: | --- | ---: | --- | ---: | ---: | --- |
"
    );

    for r in &table.registers {
        let name = &r.name;
        let access = r.access.label();
        let key = name.to_ascii_uppercase();
        let c_key = format!("{}_{key}", module.to_ascii_uppercase());
        let mut reset = "—".to_owned();
        let mut constants = vec![("OFFSET", r.offset), ("MASK", r.mask)];
        if r.access != Access::Ro {
            constants.push(("RESET", r.reset));
            reset = format!("0x{:08x}", r.reset);
        }
        let pin = match r.access {
            Access::Ro => format!("hw_{name}"),
            Access::Rw => "—".into(),
            Access::W1c | Access::Rc => format!("set_{name}"),
        };
        writeln!(
            manual,
            "| 0x{:08x} | {name} | {} | {} | 0x{:08x} | {reset} | {pin} |",
            r.offset,
            r.width,
            access.to_ascii_uppercase(),
            r.mask
        )
        .unwrap();

        writeln!(header, "\n/* {access}, {} bits */", r.width).unwrap();
        writeln!(rust, "\n// {access}, {} bits", r.width).unwrap();
        for (suffix, n) in constants {
            writeln!(header, "#define {c_key}_{suffix} UINT32_C(0x{n:08x})").unwrap();
            writeln!(rust, "pub const {key}_{suffix}: u32 = 0x{n:08x};").unwrap();
        }
        let read = if r.access == Access::Rc {
            "take"
        } else {
            "read"
        };
        let word = format!("base[{c_key}_OFFSET / 4]");
        let address = format!("base.wrapping_add(({key}_OFFSET / 4) as usize)");
        writeln!(
            header,
            "static inline uint32_t {module}_{read}_{name}(volatile uint32_t *base) {{
    return {word} & {c_key}_MASK;
}}"
        )
        .unwrap();
        writeln!(
            rust,
            "{SAFETY}
pub unsafe fn {read}_{name}(base: *mut u32) -> u32 {{
    unsafe {{ {address}.read_volatile() & {key}_MASK }}
}}"
        )
        .unwrap();
        if r.access.writable() {
            let write = if r.access == Access::W1c {
                "clear"
            } else {
                "write"
            };
            writeln!(header,
                "static inline void {module}_{write}_{name}(volatile uint32_t *base, uint32_t value) {{
    {word} = value & {c_key}_MASK;
}}").unwrap();
            writeln!(
                rust,
                "{SAFETY}
pub unsafe fn {write}_{name}(base: *mut u32, value: u32) {{
    unsafe {{ {address}.write_volatile(value & {key}_MASK) }}
}}"
            )
            .unwrap();
        }
    }
    writeln!(header, "\n#endif /* {guard} */").unwrap();
    fs::write(dir.join(format!("{module}.h")), header)?;
    fs::write(dir.join(format!("{module}.rs")), rust)?;
    fs::write(dir.join(format!("{module}.md")), manual)
}
