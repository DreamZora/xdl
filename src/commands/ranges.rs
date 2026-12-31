//! Exhaust a bounded two-state domain of a checked Xumi expression.
mod graph;

use graph::{Cone, Fault, Graph};
use num_bigint::BigInt;
use num_traits::{One, Signed, ToPrimitive, Zero};
use serde_json::{json, Number, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;
use std::process::ExitCode;

const USAGE: &str = "Usage: xumi ranges IR.json|- SIGNAL [OPTIONS]
  --assume NAME=LO:HI    constrain an input or old register (repeatable)
  --signed               interpret uint arithmetic as two's complement
  --unsigned NAME        enumerate unsigned source encodings (repeatable)
  --bits N               candidate width, default: actual width
  --allowed LO:HI        narrow the legal result interval
  --intentional-wrap     accept overflow at the actual width
  --round-even NAME:N    require nearest-even rounding of NAME / 2^N
  --limit N              maximum combinations (default 262144)
Exit: 0 safe/intentional wrap; 1 counterexample; 2 invalid input; 3 unknown.";

type Span = [BigInt; 2];

fn integer(text: &str) -> Result<BigInt, String> {
    text.parse()
        .map_err(|_| format!("expected integer, got {text:?}"))
}

fn width(text: &str) -> Result<usize, String> {
    text.parse()
        .ok()
        .filter(|n| (1..=65536).contains(n))
        .ok_or_else(|| format!("expected width in 1..65536, got {text:?}"))
}

fn interval(text: &str) -> Result<Span, String> {
    let (lo, hi) = text.split_once(':').ok_or("expected LO:HI")?;
    Ok([integer(lo)?, integer(hi)?])
}

fn limits(name: &str, bits: usize, signed: bool, request: Option<&Span>) -> Result<Span, String> {
    let high = BigInt::one() << (bits - usize::from(signed));
    let low = if signed { -&high } else { BigInt::zero() };
    let full = [low, high - 1];
    if let Some(span) = request {
        if full[0] > span[0] || span[0] > span[1] || full[1] < span[1] {
            return Err(format!(
                "{name}: expected ordered interval inside {full:?}, got {span:?}"
            ));
        }
        return Ok(span.clone());
    }
    Ok(full)
}

fn raw(value: &BigInt, bits: usize) -> BigInt {
    if !value.is_negative() && value.bits() <= bits as u64 {
        value.clone()
    } else {
        value & ((BigInt::one() << bits) - 1u8)
    }
}

fn decode(value: &BigInt, bits: usize, signed: bool) -> BigInt {
    let word = raw(value, bits);
    if signed && word.bit((bits - 1) as u64) {
        word - (BigInt::one() << bits)
    } else {
        word
    }
}

fn number(n: &BigInt) -> Number {
    n.to_string().parse().expect("decimal BigInt")
}

#[derive(Default)]
struct Options {
    signed: bool,
    intentional_wrap: bool,
    unsigned: BTreeSet<String>,
    assume: BTreeMap<String, Span>,
    bits: Option<usize>,
    allowed: Option<Span>,
    round_even: Option<(String, usize)>,
    limit: u64,
}

fn request(mut args: impl Iterator<Item = String>) -> Result<Value, String> {
    let mut opts = Options {
        limit: 262144,
        ..Default::default()
    };
    let mut paths = Vec::new();
    while let Some(arg) = args.next() {
        if arg == "--" {
            paths.extend(args);
            break;
        }
        if !arg.starts_with('-') || arg == "-" {
            paths.push(arg);
            continue;
        }
        let (key, inline) = arg
            .split_once('=')
            .map_or((arg.as_str(), None), |(k, v)| (k, Some(v)));
        let mut value = || {
            inline
                .map(str::to_owned)
                .or_else(|| args.next())
                .ok_or_else(|| format!("{key}: missing value"))
        };
        match key {
            "--signed" if inline.is_none() => opts.signed = true,
            "--intentional-wrap" if inline.is_none() => opts.intentional_wrap = true,
            "--bits" => opts.bits = Some(width(&value()?)?),
            "--unsigned" => {
                opts.unsigned.insert(value()?);
            }
            "--allowed" => opts.allowed = Some(interval(&value()?)?),
            "--limit" => {
                opts.limit = value()?
                    .parse()
                    .ok()
                    .filter(|n| *n > 0)
                    .ok_or("expected positive enumeration limit")?;
            }
            "--assume" => {
                let pair = value()?;
                let (name, span) = pair.split_once('=').ok_or("expected NAME=LO:HI")?;
                if opts
                    .assume
                    .insert(name.to_owned(), interval(span)?)
                    .is_some()
                {
                    return Err(format!("duplicate assumption for {name}"));
                }
            }
            "--round-even" => {
                let pair = value()?;
                let (name, shift) = pair.split_once(':').ok_or("expected NAME:SHIFT")?;
                opts.round_even = Some((name.to_owned(), width(shift)?));
            }
            _ => return Err(format!("invalid option {arg:?}")),
        }
    }
    let [file, signal] = paths.as_slice() else {
        return Err(USAGE.into());
    };
    let mut data = Vec::new();
    if file == "-" {
        std::io::stdin()
            .read_to_end(&mut data)
            .map_err(|e| e.to_string())?;
    } else {
        data = std::fs::read(file).map_err(|e| format!("{file}: {e}"))?;
    }
    let ir = Graph::read(serde_json::from_slice(&data).map_err(|e| format!("{file}: {e}"))?)?;
    check(&ir, signal, opts)
}

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let args: Vec<_> = args.collect();
    if args.iter().any(|a| matches!(a.as_str(), "--help" | "-h")) {
        println!("{USAGE}");
        return Ok(ExitCode::SUCCESS);
    }
    match request(args.into_iter()) {
        Ok(report) => {
            println!("{report}");
            Ok(match report["status"].as_str() {
                Some("unknown") => ExitCode::from(3),
                Some("counterexample") => ExitCode::FAILURE,
                _ => ExitCode::SUCCESS,
            })
        }
        Err(error) => {
            eprintln!("E_RANGE_INPUT: {error}");
            Ok(ExitCode::from(2))
        }
    }
}

#[derive(Default)]
struct Precision {
    ties: u64,
    mismatches: u64,
    errors: [BigInt; 3],
}

impl Precision {
    fn observe(&mut self, n: &BigInt, shift: usize, results: [&BigInt; 3]) -> BigInt {
        // Arithmetic right shift is floor division, including negative ties.
        let q = n >> shift;
        let twice = (n - (&q << shift)) << 1usize;
        let scale = BigInt::one() << shift;
        let tie = twice == scale;
        let expected = &q + u8::from(twice > scale || (tie && q.bit(0)));
        self.ties += u64::from(tie);
        self.mismatches += u64::from(&expected != results[0]);
        for (max, value) in self.errors.iter_mut().zip(results) {
            let error = (n - (value << shift)).abs();
            if error > *max {
                *max = error;
            }
        }
        expected
    }

    fn finish(self, report: &mut Value, shift: usize) {
        report["ties"] = json!(self.ties);
        report["mismatches"] = json!(self.mismatches);
        let scale = number(&(BigInt::one() << shift));
        for (key, error) in [
            "max_abs_error",
            "max_actual_abs_error",
            "max_encoded_abs_error",
        ]
        .iter()
        .zip(self.errors)
        {
            report[*key] = json!([number(&error), scale]);
        }
    }
}

fn inputs(point: &BTreeMap<&str, BigInt>) -> Value {
    Value::Object(
        point
            .iter()
            .map(|(&name, x)| (name.into(), Value::Number(number(x))))
            .collect(),
    )
}

struct Domain<'a> {
    count: BigInt,
    point: BTreeMap<&'a str, BigInt>,
    spans: Vec<Span>,
}

impl<'a> Domain<'a> {
    fn new(
        ir: &Graph,
        cone: &Cone<'a>,
        opts: &Options,
        report: &mut Value,
    ) -> Result<Self, String> {
        for name in opts.unsigned.iter().chain(opts.assume.keys()) {
            if !cone.sources.contains(name.as_str()) {
                return Err(format!(
                    "not an input or current register of this expression: {name}"
                ));
            }
        }
        let mut point = BTreeMap::new();
        let mut spans = Vec::new();
        let mut count = BigInt::one();
        report["domains"] = json!({});
        for &name in &cone.sources {
            let source = &ir.signals[name];
            let sign = ir.nodes[cone.references[name]].signed(opts.signed)
                && !opts.unsigned.contains(name);
            let assume = opts.assume.get(name);
            let span = limits(name, source.width, sign, assume)?;
            report["domains"][name] = json!({
                "role":source.role, "bits":source.width, "signed":sign,
                "origin":if assume.is_some() {"caller"} else {"type"}, "span":span.each_ref().map(number),
            });
            count *= &span[1] - &span[0] + 1u8;
            point.insert(name, span[0].clone());
            spans.push(span);
        }
        report["points"] = json!(number(&count));
        Ok(Self {
            count,
            point,
            spans,
        })
    }

    fn advance(&mut self) {
        // Odometer in sorted source order keeps the first witness deterministic.
        for (x, [lo, hi]) in self.point.values_mut().zip(&self.spans).rev() {
            if *x < *hi {
                *x += 1;
                break;
            }
            x.clone_from(lo);
        }
    }
}

fn check(ir: &Graph, signal: &str, opts: Options) -> Result<Value, String> {
    let root = ir.root(signal)?;
    let node = &ir.nodes[root];
    let signed = node.signed(opts.signed);
    if opts.signed && node.ty == "bit" {
        return Err("bit is a control, not a signed integer".into());
    }
    let bits = opts.bits.unwrap_or(node.width);
    if opts.intentional_wrap
        && (bits != node.width || opts.allowed.is_some() || opts.round_even.is_some())
    {
        return Err("intentional wrap requires actual width and no extra contract".into());
    }
    let cone = Cone::build(ir, root, opts.signed)?;
    let allowed = limits("allowed", bits, signed, opts.allowed.as_ref())?;
    let mut site = node.site();
    site["file"] = json!(ir.source);
    site["module"] = json!(ir.module);
    site["parameters"] = json!(ir.parameters);
    site["signal"] = json!(signal);
    let mut report = json!({
        "site": site, "ir_bits": node.width, "bits": bits, "signed": signed,
        "allowed": allowed.each_ref().map(number), "intentional_wrap": opts.intentional_wrap,
        "checked": 0, "limit": opts.limit, "status": "unknown",
    });
    if let Some((id, reason)) = cone.unsupported {
        report["reason"] = json!(reason);
        report["at"] = ir.nodes[id].site();
        return Ok(report);
    }
    let mut domain = Domain::new(ir, &cone, &opts, &mut report)?;
    let rounding = if let Some((name, shift)) = opts.round_even {
        let id = *cone
            .references
            .get(name.as_str())
            .ok_or("expected a referenced numerator")?;
        let n = &ir.nodes[id];
        if n.ty == "bit"
            || n.signed(opts.signed) != signed
            || (signed && opts.unsigned.contains(&name))
        {
            return Err("numerator must be a word with the result's interpretation".into());
        }
        report["round_even"] = json!({"numerator":name, "fractional_bits":shift});
        Some((id, shift))
    } else {
        None
    };
    if domain.count > BigInt::from(opts.limit) {
        report["reason"] = json!("enumeration limit exceeded");
        return Ok(report);
    }

    let mut slots = vec![Err(Fault::Operator(root)); ir.nodes.len()];
    let mut precision = Precision::default();
    let mut bounds = [BigInt::zero(), BigInt::zero()];
    let mut losses = 0u64;
    let mut first = None;
    for checked in 0..domain.count.to_u64().expect("bounded by limit") {
        let result = match cone.evaluate(&mut slots, &domain.point, rounding) {
            Ok(sample) => sample,
            Err(fault) => {
                let (id, reason) = match fault {
                    Fault::Wrap(id) => (id, "intermediate wrap".to_owned()),
                    Fault::Operator(id) => (
                        id,
                        format!(
                            "unsupported operator {} for selected interpretation",
                            ir.nodes[id].op
                        ),
                    ),
                };
                report["checked"] = json!(checked);
                report["reason"] = json!(reason);
                report["at"] = ir.nodes[id].site();
                report["inputs"] = inputs(&domain.point);
                return Ok(report);
            }
        };
        let exact = result.exact;
        if checked == 0 || exact < bounds[0] {
            bounds[0] = exact.clone();
        }
        if checked == 0 || exact > bounds[1] {
            bounds[1] = exact.clone();
        }
        let actual = decode(&exact, node.width, signed);
        let encoded = decode(&exact, bits, signed);
        let contract = result.numerator.map(|(n, shift)| {
            let expected = precision.observe(&n, shift, [&exact, &actual, &encoded]);
            (n, expected)
        });
        let reason = if actual != exact || encoded != exact {
            losses += 1;
            Some("overflow")
        } else if exact < allowed[0] || exact > allowed[1] {
            Some("outside allowed interval")
        } else if contract
            .as_ref()
            .is_some_and(|(_, expected)| *expected != exact)
        {
            Some("rounding mismatch")
        } else {
            None
        };
        if let Some(reason) = reason.filter(|_| first.is_none()) {
            let mut witness = json!({
                "reason":reason, "inputs":inputs(&domain.point), "at":ir.nodes[result.site].site(),
                "exact":number(&exact), "actual":number(&actual), "encoded":number(&encoded),
            });
            if let Some((n, expected)) = contract {
                witness["numerator"] = json!(number(&n));
                witness["expected"] = json!(number(&expected));
            }
            first = Some(witness);
        }
        domain.advance();
    }

    report["checked"] = report["points"].clone();
    report["bound"] = json!(bounds.each_ref().map(number));
    report["overflows"] = json!(losses);
    if let Some((_, shift)) = rounding {
        precision.finish(&mut report["round_even"], shift);
    }
    report["status"] = if let Some(witness) = first {
        report["witness"] = witness;
        json!(if opts.intentional_wrap {
            "intentional_wrap"
        } else {
            "counterexample"
        })
    } else {
        json!("safe")
    };
    Ok(report)
}
