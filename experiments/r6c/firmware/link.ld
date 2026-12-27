ENTRY(_start)
MEMORY {
    ROM (rx) : ORIGIN = 0x80000000, LENGTH = 1024
}
SECTIONS {
    .text : { *(.text .text.*) } > ROM
    .data : { *(.rodata* .data* .sdata* .bss* .sbss* COMMON) } > ROM
    ASSERT(SIZEOF(.data) == 0, "firmware must use only the instruction ROM")
    ASSERT(_start == 0x80000000, "unexpected reset PC")
    ASSERT(finish == 0x80000180, "unexpected exit store")
    ASSERT(stop == 0x80000184, "unexpected terminal loop")
    ASSERT(handler == 0x80000200, "mtvec and handler disagree")
    /DISCARD/ : { *(.comment) }
}
