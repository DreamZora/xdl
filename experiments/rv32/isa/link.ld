ENTRY(_start)
SECTIONS {
    . = 0x80000000;
    .text : { *(.text.start) *(.text .text.*) }
    ASSERT(. <= 0x80000800, "code overlaps data")
    . = 0x80000800;
    .data : { *(.data .data.* .sdata .sdata.*) *(.rodata .rodata.* .srodata .srodata.*) }
    .bss : { *(.bss .bss.* .sbss .sbss.* COMMON) }
    ASSERT(. <= 0x80000e00, "data overlaps signature")
    /DISCARD/ : { *(.comment) }
}
