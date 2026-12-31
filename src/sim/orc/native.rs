//! LLVM 21 C API boundary. Only the internal hardware lowering supplies IR.
//! A completed kernel owns its LLJIT and never exposes the code address.
use std::ffi::{c_char, c_int, c_uint, c_void, CStr};
use std::ptr::null_mut;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Once};
use std::time::Instant;

#[cfg(target_feature = "crt-static")]
mod static_runtime;

type Handle = *mut c_void;
type Entry = unsafe extern "C" fn(*const u128, *mut u128, *mut u128, u64, u64);

unsafe extern "C" {
    fn LLVMInitializeX86TargetInfo();
    fn LLVMInitializeX86Target();
    fn LLVMInitializeX86TargetMC();
    fn LLVMInitializeX86AsmPrinter();
    fn LLVMOrcCreateLLJIT(out: *mut Handle, builder: Handle) -> Handle;
    fn LLVMOrcDisposeLLJIT(jit: Handle) -> Handle;
    fn LLVMOrcLLJITGetTripleString(jit: Handle) -> *const c_char;
    fn LLVMOrcLLJITGetDataLayoutStr(jit: Handle) -> *const c_char;
    fn LLVMOrcLLJITGetMainJITDylib(jit: Handle) -> Handle;
    fn LLVMOrcLLJITGetObjTransformLayer(jit: Handle) -> Handle;
    fn LLVMOrcObjectTransformLayerSetTransform(
        layer: Handle,
        transform: unsafe extern "C" fn(Handle, *mut Handle) -> Handle,
        context: Handle,
    );
    fn LLVMGetBufferSize(buffer: Handle) -> usize;
    fn LLVMOrcLLJITAddLLVMIRModule(jit: Handle, dylib: Handle, module: Handle) -> Handle;
    fn LLVMOrcLLJITLookup(jit: Handle, address: *mut u64, name: *const c_char) -> Handle;
    fn LLVMContextCreate() -> Handle;
    fn LLVMOrcCreateNewThreadSafeContextFromLLVMContext(ctx: Handle) -> Handle;
    fn LLVMOrcDisposeThreadSafeContext(ctx: Handle);
    fn LLVMOrcCreateNewThreadSafeModule(module: Handle, ctx: Handle) -> Handle;
    fn LLVMCreateMemoryBufferWithMemoryRangeCopy(
        bytes: *const c_char,
        length: usize,
        name: *const c_char,
    ) -> Handle;
    fn LLVMParseIRInContext(
        ctx: Handle,
        buf: Handle,
        module: *mut Handle,
        msg: *mut *mut c_char,
    ) -> c_int;
    fn LLVMSetTarget(module: Handle, triple: *const c_char);
    fn LLVMSetDataLayout(module: Handle, layout: *const c_char);
    fn LLVMVerifyModule(module: Handle, action: c_int, msg: *mut *mut c_char) -> c_int;
    fn LLVMGetNamedFunction(module: Handle, name: *const c_char) -> Handle;
    fn LLVMIsDeclaration(function: Handle) -> c_int;
    fn LLVMGetFunctionCallConv(function: Handle) -> c_uint;
    fn LLVMGlobalGetValueType(function: Handle) -> Handle;
    fn LLVMPointerTypeInContext(ctx: Handle, space: c_uint) -> Handle;
    fn LLVMInt64TypeInContext(ctx: Handle) -> Handle;
    fn LLVMVoidTypeInContext(ctx: Handle) -> Handle;
    fn LLVMFunctionType(ret: Handle, args: *mut Handle, n: c_uint, varargs: c_int) -> Handle;
    fn LLVMDisposeModule(module: Handle);
    fn LLVMCreatePassBuilderOptions() -> Handle;
    fn LLVMDisposePassBuilderOptions(options: Handle);
    fn LLVMRunPasses(
        module: Handle,
        passes: *const c_char,
        machine: Handle,
        options: Handle,
    ) -> Handle;
    fn LLVMDisposeMessage(msg: *mut c_char);
    fn LLVMGetErrorMessage(error: Handle) -> *mut c_char;
    fn LLVMDisposeErrorMessage(msg: *mut c_char);
    fn LLVMConsumeError(error: Handle);
}

// Release resources still owned by Rust, including early returns on failed
// verification or optimization. Module ownership moves to ORC at submission.
struct Owned(Handle, unsafe extern "C" fn(Handle));

impl Drop for Owned {
    fn drop(&mut self) {
        unsafe { (self.1)(self.0) }
    }
}

#[derive(Debug)]
struct Jit {
    raw: Handle,
    // Stable callback context until LLVMOrcDisposeLLJIT finishes, even when
    // the Rust handle moves or materialization fails.
    object_bytes: Arc<AtomicUsize>,
}

// LLVM retains the object buffer: observe it before linking without replacing
// or disposing it. Count the entire object, not just its executable sections.
unsafe extern "C" fn measure_object(context: Handle, object: *mut Handle) -> Handle {
    // SAFETY: this JIT's transform receives the live counter and a pointer to
    // LLVM's current buffer handle (llvm-c/Orc.h). Neither escapes this call.
    unsafe {
        let bytes = &*context.cast::<AtomicUsize>();
        bytes.fetch_add(LLVMGetBufferSize(*object), Ordering::Relaxed);
    }
    null_mut()
}

impl Drop for Jit {
    fn drop(&mut self) {
        unsafe {
            let error = LLVMOrcDisposeLLJIT(self.raw);
            if !error.is_null() {
                LLVMConsumeError(error);
            }
        }
    }
}

#[derive(Debug)]
pub(super) struct Kernel {
    _jit: Jit,
    entry: Entry,
    pub(super) parse_ns: u64,
    pub(super) optimize_ns: u64,
    pub(super) compile_ns: u64,
    pub(super) object_bytes: usize,
}

// SAFETY: construction fully materializes the single replay symbol before
// publication. No LLVM object is accessed again until exclusive destruction.
// The code only accesses caller-provided buffers, with no shared mutable data.
unsafe impl Send for Kernel {}
unsafe impl Sync for Kernel {}

impl Kernel {
    /// # Safety
    /// Provide disjoint, aligned input, output and state buffers laid out for
    /// this exact specialization, sized for count rows and its register bank.
    /// All inputs must be initialized and state must be valid for initialized.
    /// Event kernels instead bind the three opaque pointers to a read-only
    /// array of port addresses and disjoint mutable value and unknown planes.
    /// Multiword settles use a read-only Memory<BigUint> array followed
    /// by the two disjoint u64 arenas. The untracked kernel never accesses
    /// its empty mask arena. Call sites check the corresponding layout.
    pub(super) unsafe fn run(
        &self,
        inputs: *const u128,
        outputs: *mut u128,
        state: *mut u128,
        count: u64,
        initialized: u64,
    ) {
        unsafe { (self.entry)(inputs, outputs, state, count, initialized) }
    }
}

// LLVMErrorRef is consumed by LLVMGetErrorMessage. The string uses a different
// disposer from the diagnostics returned by the parser and verifier.
unsafe fn status(error: Handle) -> Result<(), String> {
    if error.is_null() {
        return Ok(());
    }
    unsafe {
        let msg = LLVMGetErrorMessage(error);
        let reason = CStr::from_ptr(msg).to_string_lossy().into_owned();
        LLVMDisposeErrorMessage(msg);
        Err(reason)
    }
}

unsafe fn diagnostic(failed: c_int, msg: *mut c_char) -> Result<(), String> {
    unsafe {
        let result = if failed == 0 {
            Ok(())
        } else if msg.is_null() {
            Err("LLVM rejected the module".into())
        } else {
            Err(CStr::from_ptr(msg).to_string_lossy().into_owned())
        };
        if !msg.is_null() {
            LLVMDisposeMessage(msg);
        }
        result
    }
}

const SYMBOL: &CStr = c"xumi_replay";

unsafe fn verify_entry(ctx: Handle, module: Handle) -> Result<(), String> {
    // LLVM types are uniqued within a context. Check the C ABI, including
    // arity and pointer address spaces, before turning the address into Entry.
    unsafe {
        let function = LLVMGetNamedFunction(module, SYMBOL.as_ptr());
        let ptr = LLVMPointerTypeInContext(ctx, 0);
        let word = LLVMInt64TypeInContext(ctx);
        let mut args = [ptr, ptr, ptr, word, word];
        let signature = LLVMFunctionType(LLVMVoidTypeInContext(ctx), args.as_mut_ptr(), 5, 0);
        if function.is_null()
            || LLVMIsDeclaration(function) != 0
            || LLVMGetFunctionCallConv(function) != 0
            || LLVMGlobalGetValueType(function) != signature
        {
            return Err("missing or incompatible xumi_replay entry point".into());
        }
        Ok(())
    }
}

// The entire module is one specialized replay function. An interprocedural
// optimization pipeline spends time on inlining and global analyses with
// no internal callees. Keep scalar folding, loop-invariant motion and
// common-load elimination, including for the paired value and X planes.
// A single combine sweep need not reach a fixed point (e.g. masked
// storage). LLVM's optional convergence assertion terminates the process
// on such valid IR. Verify the module itself after the bounded sweeps.
const REPLAY_PASSES: &CStr = c"function-attrs,function(early-cse,\
    instcombine<no-verify-fixpoint>,simplifycfg,loop-rotate,loop-mssa(licm),\
    gvn,instcombine<no-verify-fixpoint>,simplifycfg),verify";

pub(super) fn compile(ir: &str) -> Result<Kernel, String> {
    static INIT: Once = Once::new();
    let start = Instant::now();
    INIT.call_once(|| unsafe {
        LLVMInitializeX86TargetInfo();
        LLVMInitializeX86Target();
        LLVMInitializeX86TargetMC();
        LLVMInitializeX86AsmPrinter();
    });
    // SAFETY: the JIT and context are local until the module has been verified
    // and materialized. LLVM owns all transferred handles, even on add failure.
    unsafe {
        let mut jit = null_mut();
        status(LLVMOrcCreateLLJIT(&mut jit, null_mut()))?;
        let jit = Jit {
            raw: jit,
            object_bytes: Arc::new(AtomicUsize::new(0)),
        };
        let dylib = LLVMOrcLLJITGetMainJITDylib(jit.raw);
        #[cfg(target_feature = "crt-static")]
        static_runtime::register(jit.raw, dylib)?;
        let ctx = LLVMContextCreate();
        let shared = Owned(
            LLVMOrcCreateNewThreadSafeContextFromLLVMContext(ctx),
            LLVMOrcDisposeThreadSafeContext,
        );
        let mut raw = null_mut();
        let mut msg = null_mut();
        // Parse consumes the copied buffer on both paths.
        let buf = LLVMCreateMemoryBufferWithMemoryRangeCopy(
            ir.as_ptr().cast(),
            ir.len(),
            c"xumi".as_ptr(),
        );
        diagnostic(LLVMParseIRInContext(ctx, buf, &mut raw, &mut msg), msg)?;
        let module = Owned(raw, LLVMDisposeModule);
        LLVMSetTarget(raw, LLVMOrcLLJITGetTripleString(jit.raw));
        LLVMSetDataLayout(raw, LLVMOrcLLJITGetDataLayoutStr(jit.raw));
        let mut msg = null_mut();
        const RETURN_STATUS: c_int = 2;
        diagnostic(LLVMVerifyModule(raw, RETURN_STATUS, &mut msg), msg)?;
        verify_entry(ctx, raw)?;
        let parsed = Instant::now();

        let options = Owned(
            LLVMCreatePassBuilderOptions(),
            LLVMDisposePassBuilderOptions,
        );
        status(LLVMRunPasses(
            raw,
            REPLAY_PASSES.as_ptr(),
            null_mut(),
            options.0,
        ))?;
        drop(options);
        let optimized = Instant::now();

        let tsm = LLVMOrcCreateNewThreadSafeModule(module.0, shared.0);
        std::mem::forget(module);
        drop(shared);
        LLVMOrcObjectTransformLayerSetTransform(
            LLVMOrcLLJITGetObjTransformLayer(jit.raw),
            measure_object,
            Arc::as_ptr(&jit.object_bytes).cast_mut().cast(),
        );
        status(LLVMOrcLLJITAddLLVMIRModule(jit.raw, dylib, tsm))?;
        let mut address = 0;
        status(LLVMOrcLLJITLookup(jit.raw, &mut address, SYMBOL.as_ptr()))?;
        if address == 0 {
            return Err("null xumi_replay address".into());
        }
        // 64-bit in-process executor. Kernel keeps the executable code alive.
        Ok(Kernel {
            object_bytes: jit.object_bytes.load(Ordering::Relaxed),
            _jit: jit,
            entry: std::mem::transmute::<u64, Entry>(address),
            parse_ns: (parsed - start).as_nanos() as u64,
            optimize_ns: (optimized - parsed).as_nanos() as u64,
            compile_ns: optimized.elapsed().as_nanos() as u64,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const COPY: &str = "define void @xumi_replay(ptr %i, ptr %o, ptr %s, i64 %n, i64 %init) {
        %input = load i128, ptr %i
        store i128 %input, ptr %o
        store i64 %init, ptr %s
        ret void
    }";

    #[test]
    fn linked_code_can_be_shared_with_private_buffers() {
        let kernel = compile(COPY).unwrap();
        assert!(kernel.object_bytes > 0);
        std::thread::scope(|scope| {
            for bit in 0..=1 {
                let k = &kernel;
                scope.spawn(move || {
                    let input = (1u128 << 127) + bit;
                    let mut output = 0;
                    let mut state = 0;
                    unsafe { k.run(&input, &mut output, &mut state, 1, bit as u64) };
                    assert_eq!((output, state), (input, bit));
                });
            }
        });
    }

    #[test]
    fn reject_parser_verifier_and_abi_errors_before_materialization() {
        assert!(compile("not IR").is_err());
        let bad = COPY.replace(
            "ret void",
            "br label %exit\nexit: %bad = phi i64 [0, %exit]\nret void",
        );
        assert!(compile(&bad).unwrap_err().contains("PHI"));
        assert!(compile("define void @xumi_replay() {ret void}").is_err());
        assert!(compile(&COPY.replace("xumi_replay", "other")).is_err());
        assert!(compile(&COPY.replace("define void", "define fastcc void")).is_err());
        assert!(compile(COPY).is_ok());
    }
}
