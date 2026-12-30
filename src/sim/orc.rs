//! Native implicit-edge batches and explicit event graphs. A plan owns the code,
//! each runner owns its registers and memories. Packed data retains a plan key.
mod event;
pub(super) use event::{EventKernel, Settle};
mod lower;
mod native;
mod wide;

use super::{first_reset, storage, validate_ports, Role, Sample, Signal, SimulationPlan, Values};
use super::{Bank, Interpreter};
use crate::{Error, Result};
use num_bigint::BigUint;
use num_traits::{One, ToPrimitive};
use std::borrow::Cow;
use std::sync::Arc;
use std::time::Instant;

#[derive(Debug)]
pub(super) struct Compiled {
    // Clones of this key neither retain the graph nor allow a later plan
    // allocated at the same address to accept the old packed layout.
    key: Arc<()>,
    kernel: native::Kernel,
    lower_ns: u64,
    layout: Layout,
}

#[derive(Debug)]
enum Layout {
    Batch(lower::Layout),
    Wide(wide::Layout),
}

/// Timings of the original compilation, unchanged on a plan hit.
#[derive(Debug, Clone, Copy)]
pub struct OrcTimings {
    pub lower_ns: u64,
    pub parse_ns: u64,
    pub optimize_ns: u64,
    pub compile_ns: u64,
}

impl SimulationPlan {
    pub fn has_orc(&self) -> bool {
        matches!(self.native.get(), Some(Ok(_)))
    }

    fn compile_orc(&self) -> Result<Compiled> {
        // Reuse implicit-edge eligibility, checked operand slots and snapshots.
        let sim = super::Interpreter::create(self.design(), Some(&self.steps), "ORC")?;
        let start = Instant::now();
        let (ir, layout) = match sim.circuit.bank {
            Bank::Big(_) => {
                let (ir, layout) = wide::lower(&sim.circuit, false)?;
                (ir, Layout::Wide(layout))
            }
            _ => {
                let (ir, layout) = lower::lower(&sim);
                (ir, Layout::Batch(layout))
            }
        };
        let lower_ns = start.elapsed().as_nanos() as u64;
        let kernel = native::compile(&ir)
            .map_err(|message| Error::new(self.design().at, "E_ORC", message))?;
        Ok(Compiled {
            key: Arc::new(()),
            kernel,
            lower_ns,
            layout,
        })
    }

    /// Create a fresh runner, compiling this exact checked plan at most once.
    pub fn orc(&self) -> Result<Orc<'_>> {
        let compiled = self
            .native
            .get_or_init(|| self.compile_orc())
            .as_ref()
            .map_err(Clone::clone)?;
        let inputs = storage(self.design(), false)
            .take_while(|s| matches!(s.role, Role::Input))
            .collect();
        let outputs: Vec<_> = self
            .design()
            .signals
            .iter()
            .filter(|s| matches!(s.role, Role::Output { .. }))
            .collect();
        let runner = match &compiled.layout {
            Layout::Batch(layout) => Runner::Batch(layout.initial(self.design())),
            Layout::Wide(layout) => {
                let mut sim = Box::new(Interpreter::create(
                    self.design(),
                    Some(&self.steps),
                    "ORC",
                )?);
                sim.circuit.native =
                    Some(Settle::Wide(layout.bind(&compiled.kernel, &sim.circuit)));
                Runner::Wide(sim)
            }
        };
        let wide_outputs = outputs.iter().any(|s| s.ty.width() > 128).then(|| {
            outputs
                .iter()
                .map(|s| s.ty.width().div_ceil(128))
                .collect::<Arc<[usize]>>()
        });
        Ok(Orc {
            plan: self,
            compiled,
            inputs,
            outputs,
            runner,
            wide_outputs,
            initialized: false,
        })
    }
}

enum Runner<'a> {
    Batch(Vec<u128>),
    Wide(Box<Interpreter<'a>>),
}

impl std::fmt::Debug for Orc<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Orc")
            .field("compiled", self.compiled)
            .field("initialized", &self.initialized)
            .finish_non_exhaustive()
    }
}

pub struct Orc<'a> {
    plan: &'a SimulationPlan,
    compiled: &'a Compiled,
    inputs: Vec<&'a Signal>,
    outputs: Vec<&'a Signal>,
    runner: Runner<'a>,
    wide_outputs: Option<Arc<[usize]>>,
    initialized: bool,
}

/// Packed stimuli can be reused by a fresh runner on the same plan.
#[derive(Debug)]
pub struct OrcInputs<'a> {
    key: Cow<'a, Arc<()>>,
    rows: usize,
    first_active: bool,
    data: Vec<u128>,
}

impl OrcInputs<'_> {
    /// Retain these packed words without keeping the graph or JIT alive.
    /// A fresh runner must still pass the same plan identity check.
    pub fn into_owned(self) -> OrcInputs<'static> {
        OrcInputs {
            key: Cow::Owned(self.key.into_owned()),
            rows: self.rows,
            first_active: self.first_active,
            data: self.data,
        }
    }

    pub fn len(&self) -> usize {
        self.rows
    }
    pub fn is_empty(&self) -> bool {
        self.rows == 0
    }
}

/// Each sample occupies two contiguous rows in output declaration order.
/// A port occupies ceil(width/128) low-first chunks. For designs with only
/// narrow outputs this remains one entry per port. Use copy_outputs to
/// decode a full row without inspecting the packing.
#[derive(Debug)]
pub struct OrcTrace {
    data: Vec<u128>,
    rows: usize,
    width: usize,
    wide_outputs: Option<Arc<[usize]>>,
    clocked: bool,
    initial: bool,
}

impl OrcTrace {
    pub fn len(&self) -> usize {
        self.rows
    }
    pub fn is_empty(&self) -> bool {
        self.rows == 0
    }
    pub fn before(&self, index: usize) -> Option<&[u128]> {
        assert!(index < self.rows);
        (self.clocked && (index != 0 || self.initial)).then(|| self.row(2 * index))
    }
    pub fn after(&self, index: usize) -> &[u128] {
        assert!(index < self.rows);
        self.row(2 * index + 1)
    }
    /// Decode a row from before/after into one integer per output pin.
    pub fn copy_outputs(&self, mut row: &[u128], out: &mut [BigUint]) {
        assert_eq!(row.len(), self.width);
        if let Some(widths) = &self.wide_outputs {
            assert_eq!(widths.len(), out.len());
            for (&size, value) in widths.iter().zip(out) {
                unpack(value, row.split_off(..size).unwrap());
            }
        } else {
            assert_eq!(out.len(), row.len());
            for (value, &v) in out.iter_mut().zip(row) {
                value.assign_from_slice(&[
                    v as u32,
                    (v >> 32) as u32,
                    (v >> 64) as u32,
                    (v >> 96) as u32,
                ]);
            }
        }
    }

    fn row(&self, index: usize) -> &[u128] {
        let start = index * self.width;
        &self.data[start..start + self.width]
    }
}

// LLVM ORC targets little-endian x86-64. The JIT limb and packed trace
// formats both order words least significant first.
fn assign_digits(value: &mut BigUint, words: &[u64]) {
    // SAFETY: u64s are aligned for u32, all bits initialized, no padding.
    let digits = unsafe { std::slice::from_raw_parts(words.as_ptr().cast(), words.len() * 2) };
    value.assign_from_slice(digits);
}

fn unpack(value: &mut BigUint, row: &[u128]) {
    // SAFETY: same alignment and layout guarantees as assign_digits.
    let words = unsafe { std::slice::from_raw_parts(row.as_ptr().cast(), row.len() * 2) };
    assign_digits(value, words);
}

fn chunks(value: &BigUint, width: usize) -> impl Iterator<Item = u128> + '_ {
    let mut digits = value.iter_u64_digits();
    (0..width.div_ceil(128)).map(move |_| {
        let lo = digits.next().unwrap_or(0);
        let hi = digits.next().unwrap_or(0);
        u128::from(lo) | (u128::from(hi) << 64)
    })
}

impl<'a> Orc<'a> {
    /// Complete in-memory object submitted to the native linker, in bytes.
    pub fn object_bytes(&self) -> usize {
        self.compiled.kernel.object_bytes
    }

    pub fn timings(&self) -> OrcTimings {
        let kernel = &self.compiled.kernel;
        OrcTimings {
            lower_ns: self.compiled.lower_ns,
            parse_ns: kernel.parse_ns,
            optimize_ns: kernel.optimize_ns,
            compile_ns: kernel.compile_ns,
        }
    }

    pub fn outputs(&self) -> impl ExactSizeIterator<Item = &'a Signal> + '_ {
        self.outputs.iter().copied()
    }

    pub fn validate(&self, values: &Values, outputs: bool) -> Result<()> {
        let (ports, label) = if outputs {
            (&self.outputs, "output")
        } else {
            (&self.inputs, "input")
        };
        validate_ports(
            self.plan.design(),
            ports.iter().copied(),
            label,
            values,
            |v| Some(v),
        )
    }

    pub fn batch(&self) -> OrcInputs<'a> {
        OrcInputs {
            key: Cow::Borrowed(&self.compiled.key),
            rows: 0,
            data: Vec::new(),
            first_active: false,
        }
    }

    /// True when the inputs belong to exactly this compiled plan.
    pub fn accepts(&self, batch: &OrcInputs<'_>) -> bool {
        Arc::ptr_eq(&self.compiled.key, &batch.key)
    }

    fn check_plan(&self, batch: &OrcInputs<'_>) -> Result<()> {
        if !self.accepts(batch) {
            return Err(Error::new(
                self.plan.design().at,
                "E_VECTOR",
                "ORC batch belongs to a different simulation plan",
            ));
        }
        Ok(())
    }

    pub fn push(&self, batch: &mut OrcInputs<'a>, inputs: &Values) -> Result<()> {
        self.check_plan(batch)?;
        self.validate(inputs, false)?;
        if batch.is_empty() {
            if let Some(d) = self.plan.design().domains.values().next() {
                let pin = d.reset.as_ref().expect("validated synchronous reset");
                batch.first_active = inputs[pin].is_one() == d.active_high;
                if !self.initialized {
                    first_reset(d, batch.first_active)?;
                }
            }
        }
        match &self.compiled.layout {
            Layout::Batch(_) => batch.data.extend(
                self.inputs
                    .iter()
                    .map(|s| inputs[&s.name].to_u128().expect("validated scalar graph")),
            ),
            Layout::Wide(layout) => {
                if batch.rows >= layout.batch_rows {
                    return Err(Error::new(
                        self.plan.design().at,
                        "E_VECTOR",
                        format!(
                            "packed ORC input and trace exceed 256 MiB; at most {} rows per batch",
                            layout.batch_rows
                        ),
                    ));
                }
                for signal in &self.inputs {
                    batch
                        .data
                        .extend(chunks(&inputs[&signal.name], signal.ty.width()));
                }
            }
        }
        batch.rows += 1;
        Ok(())
    }

    pub fn prepare<'m>(
        &self,
        inputs: impl IntoIterator<Item = &'m Values>,
    ) -> Result<OrcInputs<'a>> {
        let mut batch = self.batch();
        for row in inputs {
            self.push(&mut batch, row)?;
        }
        self.check_nonempty(&batch)?;
        Ok(batch)
    }

    fn check_nonempty(&self, batch: &OrcInputs<'_>) -> Result<()> {
        if batch.is_empty() {
            return Err(Error::new(
                self.plan.design().at,
                "E_VECTOR",
                "empty ORC input batch",
            ));
        }
        Ok(())
    }

    /// Execute one whole batch. Successful calls continue from the last edge.
    pub fn replay(&mut self, batch: &OrcInputs<'_>) -> Result<OrcTrace> {
        let (trace, error) = self.replay_prefix(batch)?;
        error.map_or(Ok(trace), Err)
    }

    /// Return the successful prefix and first hardware failure, if any.
    /// The failed sample commits only when the fault is in post-edge
    /// observation; no later sample executes. This lets streaming callers
    /// report any earlier expectation mismatch before the hardware failure.
    pub fn replay_prefix(&mut self, batch: &OrcInputs<'_>) -> Result<(OrcTrace, Option<Error>)> {
        self.check_plan(batch)?;
        self.check_nonempty(batch)?;
        let domain = self.plan.design().domains.values().next();
        if let Some(d) = domain {
            // A batch prepared on a running model may be used on a fresh one.
            if !self.initialized {
                first_reset(d, batch.first_active)?;
            }
        }
        let too_large = || Error::new(self.plan.design().at, "E_VECTOR", "ORC trace too large");
        let width = self
            .wide_outputs
            .as_ref()
            .map_or(self.outputs.len(), |sizes| sizes.iter().sum());
        let size = batch
            .rows
            .checked_mul(2)
            .and_then(|n| n.checked_mul(width))
            .ok_or_else(too_large)?;
        let mut data = Vec::new();
        data.try_reserve_exact(size).map_err(|_| too_large())?;
        data.resize(size, 0);
        let initial = self.initialized;
        let failure = match (&mut self.runner, &self.compiled.layout) {
            (Runner::Batch(state), Layout::Batch(layout)) => {
                // SAFETY: the borrowed plan owns this kernel and fixes all three strides.
                // push constructs the input rows. State and output storage are disjoint;
                // zero-width buffers are never accessed by the generated IR.
                unsafe {
                    self.compiled.kernel.run(
                        batch.data.as_ptr(),
                        data.as_mut_ptr(),
                        state.as_mut_ptr(),
                        batch.rows as u64,
                        u64::from(initial),
                    );
                }
                self.initialized = domain.is_some();
                layout.error(state, self.plan.design(), &self.outputs)
            }
            (Runner::Wide(sim), Layout::Wide(_)) => {
                let failure = wide::replay(sim, batch, &mut data, width);
                self.initialized = sim.initialized;
                failure
            }
            _ => unreachable!("runner belongs to this compiled layout"),
        };
        let rows = failure.as_ref().map_or(batch.rows, |(row, _)| *row);
        Ok((
            OrcTrace {
                data,
                width,
                wide_outputs: self.wide_outputs.clone(),
                rows,
                clocked: self.initialized,
                initial,
            },
            failure.map(|(_, e)| e),
        ))
    }

    pub fn step(&mut self, inputs: &Values) -> Result<Sample> {
        let batch = self.prepare([inputs])?;
        let trace = self.replay(&batch)?;
        let pins = |row: &[u128]| {
            let mut values = vec![BigUint::ZERO; self.outputs.len()];
            trace.copy_outputs(row, &mut values);
            self.outputs()
                .zip(values)
                .map(|(s, v)| (s.name.clone(), v))
                .collect()
        };
        Ok(Sample {
            before: trace.before(0).map(pins),
            after: pins(trace.after(0)),
        })
    }
}
