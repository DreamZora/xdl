ENTRY(_start)
MEMORY {
    ROM (rx) : ORIGIN = 0x80000000, LENGTH = 1024
    RAM (rw) : ORIGIN = 0x80000400, LENGTH = 1024
}
SECTIONS {
    .text : { *(.text .text.*) } > ROM
    .data : { *(.data .data.* .sdata .sdata.* .bss .bss.* .sbss .sbss.* COMMON) } > RAM
    ASSERT(SIZEOF(.data) == 0, "the interrupt log must start in empty RAM")
    ASSERT(handler == 0x80000200, "mtvec must point at the trap handler")
    /DISCARD/ : { *(.comment) }
}
