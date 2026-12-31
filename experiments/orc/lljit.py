"""Small LLVM-C bridge for the optional Linux x86-64 ORC measurement."""

import ctypes as c
from functools import cache
import platform
import subprocess
import sys


@cache
def library():
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise RuntimeError("ORC probe requires Linux x86-64")
    path = subprocess.check_output(
        ["llvm-config", "--link-shared", "--libfiles"], text=True, timeout=10
    ).strip()
    lib = c.CDLL(path)
    ptr, string = c.c_void_p, c.c_char_p
    out = c.POINTER(ptr)

    def bind(name, result, *args):
        fn = getattr(lib, "LLVM" + name)
        fn.restype, fn.argtypes = result, args
        return fn

    for component in ("TargetInfo", "Target", "TargetMC", "AsmPrinter"):
        bind("InitializeX86" + component, None)()
    bind("OrcCreateLLJIT", ptr, out, ptr)
    bind("OrcDisposeLLJIT", ptr, ptr)
    bind("OrcLLJITGetMainJITDylib", ptr, ptr)
    bind("ContextCreate", ptr)
    bind("OrcCreateNewThreadSafeContextFromLLVMContext", ptr, ptr)
    bind("OrcDisposeThreadSafeContext", None, ptr)
    bind("CreateMemoryBufferWithMemoryRangeCopy", ptr, string, c.c_size_t, string)
    bind("ParseIRInContext", c.c_int, ptr, ptr, out, out)
    bind("VerifyModule", c.c_int, ptr, c.c_int, out)
    bind("DisposeModule", None, ptr)
    bind("DisposeMessage", None, ptr)
    bind("GetErrorMessage", ptr, ptr)
    bind("DisposeErrorMessage", None, ptr)
    bind("OrcCreateNewThreadSafeModule", ptr, ptr, ptr)
    bind("OrcLLJITAddLLVMIRModule", ptr, ptr, ptr, ptr)
    bind("OrcLLJITLookup", ptr, ptr, c.POINTER(c.c_uint64), string)
    return lib


def _check(lib, error):
    if error:
        msg = lib.LLVMGetErrorMessage(error)
        try:
            raise RuntimeError(c.string_at(msg).decode())
        finally:
            lib.LLVMDisposeErrorMessage(msg)


def _module(lib, text):
    raw = lib.LLVMContextCreate()
    ctx = lib.LLVMOrcCreateNewThreadSafeContextFromLLVMContext(raw)
    try:
        buf = lib.LLVMCreateMemoryBufferWithMemoryRangeCopy(text, len(text), b"xumi")
        module, msg = c.c_void_p(), c.c_void_p()
        # ParseIRInContext consumes the memory buffer, even on error.
        if lib.LLVMParseIRInContext(raw, buf, c.byref(module), c.byref(msg)):
            try:
                raise ValueError(c.string_at(msg).decode())
            finally:
                lib.LLVMDisposeMessage(msg)
        try:
            if lib.LLVMVerifyModule(module, 2, c.byref(msg)):  # LLVMReturnStatusAction
                lib.LLVMDisposeModule(module)
                raise ValueError(c.string_at(msg).decode())
        finally:
            lib.LLVMDisposeMessage(msg)
        return lib.LLVMOrcCreateNewThreadSafeModule(module, ctx)
    finally:
        # ThreadSafeModule retains its own reference.
        lib.LLVMOrcDisposeThreadSafeContext(ctx)


class Kernel:
    """Own one JIT and its single entry point. Never use the address after close."""

    def __init__(self, text):
        self.lib = lib = library()
        self.jit = c.c_void_p()
        _check(lib, lib.LLVMOrcCreateLLJIT(c.byref(self.jit), None))
        try:
            dylib = lib.LLVMOrcLLJITGetMainJITDylib(self.jit)
            module = _module(lib, text.encode("ascii"))
            _check(lib, lib.LLVMOrcLLJITAddLLVMIRModule(self.jit, dylib, module))
            addr = c.c_uint64()
            _check(lib, lib.LLVMOrcLLJITLookup(self.jit, c.byref(addr), b"xumi_step"))
            self._run = c.CFUNCTYPE(None, c.POINTER(c.c_uint64))(addr.value)
        except BaseException:
            self.close()
            raise

    def run(self, words):
        if not self.jit:
            raise RuntimeError("closed ORC model")
        self._run(words)

    def close(self):
        if self.jit:
            jit, self.jit = self.jit, None
            _check(self.lib, self.lib.LLVMOrcDisposeLLJIT(jit))
