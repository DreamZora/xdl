ENTRY(_start)
MEMORY {
    ROM (rx) : ORIGIN = 0x80000000, LENGTH = 1024
    RAM (rw) : ORIGIN = 0x80001000, LENGTH = 4096
}
SECTIONS {
    .text : { *(.text .text.*) } > ROM
    .data : { *(.rodata* .data* .sdata* .bss* .sbss* COMMON) } > RAM
    ASSERT(SIZEOF(.data) == 0, "N4a data RAM is preloaded independently")
    ASSERT(_start == 0x80000000, "reset PC does not match ROM base")
    /DISCARD/ : { *(.comment) }
}
