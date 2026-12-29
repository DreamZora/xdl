//! LLVM can fold replay buffer operations into libc calls. A static executable
//! has no dynamic symbol table for LLJIT to search, so bind the calls directly.
use super::{status, Handle};
use std::ffi::{c_char, c_int, c_void};

// LLVM 21 llvm-c/Orc.h: LLVMJITEvaluatedSymbol and LLVMOrcCSymbolMapPair.
#[repr(C)]
struct Symbol {
    address: u64,
    generic_flags: u8,
    target_flags: u8,
}

#[repr(C)]
struct Pair {
    name: Handle,
    symbol: Symbol,
}

unsafe extern "C" {
    fn LLVMOrcLLJITMangleAndIntern(jit: Handle, name: *const c_char) -> Handle;
    fn LLVMOrcAbsoluteSymbols(pairs: *mut Pair, count: usize) -> Handle;
    fn LLVMOrcJITDylibDefine(dylib: Handle, unit: Handle) -> Handle;
    fn LLVMOrcDisposeMaterializationUnit(unit: Handle);

    fn memset(dst: *mut c_void, value: c_int, size: usize) -> *mut c_void;
    fn memcpy(dst: *mut c_void, src: *const c_void, size: usize) -> *mut c_void;
    fn memmove(dst: *mut c_void, src: *const c_void, size: usize) -> *mut c_void;
}

/// Safety: `dylib` must be the main library of this live, in-process LLJIT.
pub(super) unsafe fn register(jit: Handle, dylib: Handle) -> Result<(), String> {
    const EXPORTED: u8 = 1;
    const CALLABLE: u8 = 1 << 2;
    let mut pairs = [
        (c"memset", memset as *const ()),
        (c"memcpy", memcpy as *const ()),
        (c"memmove", memmove as *const ()),
    ]
    .map(|(name, address)| Pair {
        name: unsafe { LLVMOrcLLJITMangleAndIntern(jit, name.as_ptr()) },
        symbol: Symbol {
            address: address as u64,
            generic_flags: EXPORTED | CALLABLE,
            target_flags: 0,
        },
    });
    // AbsoluteSymbols consumes the interned names, not the backing array.
    // Define takes ownership of the unit only on success.
    unsafe {
        let unit = LLVMOrcAbsoluteSymbols(pairs.as_mut_ptr(), pairs.len());
        let error = LLVMOrcJITDylibDefine(dylib, unit);
        if !error.is_null() {
            LLVMOrcDisposeMaterializationUnit(unit);
        }
        status(error)
    }
}
