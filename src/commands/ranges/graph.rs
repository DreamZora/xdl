//! Only the selected top-level expression participates. References to registers
//! stop at the old value, even when checking that register's own next state.
use super::{decode, integer, raw, BigInt};
use num_traits::{Signed, Zero};
use serde::Deserialize;
use serde_json::{json, Map, Number, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize)]
pub(super) struct Graph {
    pub module: String,
    pub source: String,
    pub parameters: Map<String, Value>,
    pub nodes: Vec<Node>,
    pub signals: BTreeMap<String, Signal>,
    format: String,
}

#[derive(Deserialize)]
pub(super) struct Signal {
    pub role: String,
    pub width: usize,
    #[serde(rename = "type")]
    ty: Option<String>,
    bind: Option<usize>,
    drive: Option<usize>,
    next: Option<usize>,
}

#[derive(Deserialize)]
pub(super) struct Node {
    id: usize,
    pub op: String,
    args: Vec<usize>,
    at: Map<String, Value>,
    #[serde(rename = "type")]
    pub ty: String,
    pub width: usize,
    signal: Option<String>,
    low: Option<usize>,
    value: Option<Number>,
}

impl Node {
    pub fn site(&self) -> Value {
        let mut at = Value::Object(self.at.clone());
        at["op"] = json!(self.op);
        at
    }

    pub fn signed(&self, legacy: bool) -> bool {
        self.ty.starts_with("sint[") || (legacy && self.ty.starts_with("uint["))
    }
}

fn module_format(v: &Value) -> bool {
    matches!(v["format"].as_str(), Some("xumi-ir-v1" | "xumi-ir-v2"))
}

impl Graph {
    pub fn read(mut v: Value) -> Result<Self, String> {
        if matches!(
            v["format"].as_str(),
            Some("xumi-project-v1" | "xumi-project-v2")
        ) {
            let name = v["top"].as_str().ok_or("missing project top")?.to_owned();
            let units = v["definitions"]
                .as_object_mut()
                .ok_or("missing definitions")?;
            for (key, unit) in &*units {
                if !module_format(unit) {
                    return Err(format!("unsupported IR format in {key}"));
                }
            }
            v = units.remove(&name).ok_or("missing top definition")?;
        }
        if !module_format(&v) {
            return Err("expected checked Xumi module or project IR (v1 or v2)".into());
        }
        serde_json::from_value(v).map_err(|e| e.to_string())
    }

    pub fn root(&self, name: &str) -> Result<usize, String> {
        let error = || format!("{name}: expected a wire, driven output or register update");
        let signal = self.signals.get(name).ok_or_else(error)?;
        let id = match signal.role.as_str() {
            "wire" => signal.bind,
            "output" => signal.drive,
            "register" => signal.next,
            _ => None,
        }
        .ok_or_else(error)?;
        self.check_ref(name, id)?;
        Ok(id)
    }

    fn check_ref(&self, name: &str, id: usize) -> Result<&Signal, String> {
        let node = self
            .nodes
            .get(id)
            .ok_or_else(|| format!("invalid IR node index {id}"))?;
        let signal = self
            .signals
            .get(name)
            .ok_or_else(|| format!("missing signal {name}"))?;
        if (signal.role == "wire") != signal.bind.is_some() {
            return Err(format!("{name}: invalid wire binding"));
        }
        if signal.width != node.width || signal.ty.as_ref().is_some_and(|ty| *ty != node.ty) {
            return Err(format!("{name}: wrong type or width at node {id}"));
        }
        Ok(signal)
    }

    // Validate widths and arity once, before indexing operand slots in the evaluator.
    fn validate(&self, id: usize) -> Result<&Node, String> {
        let error = || format!("invalid IR node {id}");
        let n = self.nodes.get(id).ok_or_else(error)?;
        let bits = n.width;
        let valid_type = (bits == 1 && matches!(n.ty.as_str(), "bit" | "clock" | "reset"))
            || n.ty == format!("uint[{bits}]")
            || (self.format == "xumi-ir-v2" && n.ty == format!("sint[{bits}]"));
        if n.id != id
            || !(1..=1_048_576).contains(&bits)
            || !valid_type
            || n.args.iter().any(|&i| i >= self.nodes.len())
        {
            return Err(error());
        }
        let width = |i: &usize| self.nodes[*i].width;
        let a = n.args.as_slice();
        let valid = match n.op.as_str() {
            "const" => a.is_empty() && n.value.is_some(),
            "ref" => a.is_empty() && n.signal.is_some(),
            "!" => matches!(a, [x] if bits == 1 && width(x) == 1),
            "slice" | "bit_at" => matches!(a, [x] if
                n.low.is_some_and(|k| k <= width(x) && bits <= width(x) - k)),
            "mux" => {
                matches!(a, [c, x, y] if width(c) == 1 && width(x) == bits && width(y) == bits)
            }
            "cat" | "smul" | "umul" => {
                matches!(a, [x, y] if width(x).checked_add(width(y)) == Some(bits))
            }
            "+&" => matches!(a, [x, y] if width(x) == bits - 1 && width(x) == width(y)),
            "+%" | "-%" | "&" | "|" | "^" => {
                matches!(a, [x, y] if width(x) == bits && width(y) == bits)
            }
            "==" | "!=" | "<" | ">" | "<=" | ">=" => {
                matches!(a, [x, y] if bits == 1 && width(x) == width(y))
            }
            _ => true, // Unsupported operations yield unknown, not a fabricated bound.
        };
        valid.then_some(n).ok_or_else(error)
    }
}

pub(super) struct Cone<'a> {
    graph: &'a Graph,
    root: usize,
    legacy: bool,
    order: Vec<usize>,
    constants: BTreeMap<usize, BigInt>,
    pub sources: BTreeSet<&'a str>,
    pub references: BTreeMap<&'a str, usize>,
    pub unsupported: Option<(usize, String)>,
}

impl<'a> Cone<'a> {
    pub fn build(graph: &'a Graph, root: usize, legacy: bool) -> Result<Self, String> {
        let mut plan = Self {
            graph,
            root,
            legacy,
            order: Vec::new(),
            constants: BTreeMap::new(),
            references: BTreeMap::new(),
            sources: BTreeSet::new(),
            unsupported: None,
        };
        // Iterative postorder also handles deep chains of wire aliases.
        let mut marks = vec![0; graph.nodes.len()];
        let mut pending = vec![(root, false)];
        while let Some((id, done)) = pending.pop() {
            if done {
                marks[id] = 2;
                plan.order.push(id);
                continue;
            }
            let n = graph.validate(id)?;
            match marks[id] {
                2 => continue,
                1 => return Err(format!("IR cycle at node {id}")),
                _ => marks[id] = 1,
            }
            pending.push((id, true));
            pending.extend(n.args.iter().map(|&i| (i, false)));
            if n.op == "ref" {
                let name = n.signal.as_deref().unwrap();
                plan.references.insert(name, id);
                let signal = graph.check_ref(name, id)?;
                match signal.role.as_str() {
                    "wire" => {
                        let target = signal.bind.ok_or_else(|| format!("unbound wire {name}"))?;
                        graph.check_ref(name, target)?;
                        pending.push((target, false));
                    }
                    "input" | "register" => {
                        plan.sources.insert(name);
                    }
                    role => {
                        plan.unsupported =
                            Some((id, format!("unsupported source {name} ({role})")));
                        break;
                    }
                }
            } else if n.op == "const" {
                let value = integer(&n.value.as_ref().unwrap().to_string())?;
                if value.is_negative() || value.bits() > n.width as u64 {
                    return Err(format!("invalid constant at node {id}"));
                }
                plan.constants.insert(id, value);
            }
        }
        Ok(plan)
    }

    pub fn evaluate(
        &self,
        values: &mut [Result<Sample, Fault>],
        point: &BTreeMap<&str, BigInt>,
        rounding: Option<(usize, usize)>,
    ) -> Result<Observation, Fault> {
        for &id in &self.order {
            values[id] = self.compute(&self.graph.nodes[id], values, point);
        }
        let result = values[self.root].as_ref().map_err(|e| *e)?;
        let numerator = if let Some((id, shift)) = rounding {
            let sample = values[id].as_ref().map_err(|e| *e)?;
            let node = &self.graph.nodes[id];
            Some((
                decode(sample.bits()?, node.width, node.signed(self.legacy)),
                shift,
            ))
        } else {
            None
        };
        let root = &self.graph.nodes[self.root];
        let exact = result.exact(root.width, root.signed(self.legacy));
        Ok(Observation {
            exact,
            site: result.site,
            numerator,
        })
    }

    fn compute(
        &self,
        n: &Node,
        slots: &[Result<Sample, Fault>],
        point: &BTreeMap<&str, BigInt>,
    ) -> Result<Sample, Fault> {
        let id = n.id;
        let bits = n.width;
        let signed = n.signed(self.legacy);
        let width = |i: &usize| self.graph.nodes[*i].width;
        let bits_of = |i: &usize| slots[*i].as_ref().map_err(|e| *e)?.bits();
        let value = match (n.op.as_str(), n.args.as_slice()) {
            ("ref", _) => {
                let name = n.signal.as_deref().unwrap();
                if let Some(target) = self.graph.signals[name].bind {
                    return slots[target].clone();
                }
                raw(&point[name], bits)
            }
            ("const", _) => self.constants[&id].clone(),
            ("mux", [c, a, b]) => {
                // Never propagate a lost carry or fault on the unselected branch.
                let selected = if bits_of(c)?.is_zero() { b } else { a };
                return slots[*selected].clone();
            }
            ("slice" | "bit_at", [a]) => raw(&(bits_of(a)? >> n.low.unwrap()), bits),
            ("!", [a]) => BigInt::from(bits_of(a)?.is_zero()),
            ("+%" | "-%", [a, b]) => {
                let lhs = decode(bits_of(a)?, bits, signed);
                let rhs = decode(bits_of(b)?, bits, signed);
                let exact = if n.op == "+%" { lhs + rhs } else { lhs - rhs };
                if decode(&exact, bits, signed) != exact {
                    return Ok(Sample {
                        site: id,
                        value: exact,
                        overflow: true,
                    });
                }
                raw(&exact, bits)
            }
            ("+&", [a, b]) if !signed => bits_of(a)? + bits_of(b)?,
            ("cat", [a, b]) => (bits_of(a)? << width(b)) | bits_of(b)?,
            ("umul", [a, b]) => bits_of(a)? * bits_of(b)?,
            ("smul", [a, b]) => raw(
                &(decode(bits_of(a)?, width(a), true) * decode(bits_of(b)?, width(b), true)),
                bits,
            ),
            ("&", [a, b]) => bits_of(a)? & bits_of(b)?,
            ("|", [a, b]) => bits_of(a)? | bits_of(b)?,
            ("^", [a, b]) => bits_of(a)? ^ bits_of(b)?,
            // Signed order is already lowered by the compiler. A reporting
            // override never changes the comparator in the checked circuit.
            ("==", [a, b]) => BigInt::from(bits_of(a)? == bits_of(b)?),
            ("!=", [a, b]) => BigInt::from(bits_of(a)? != bits_of(b)?),
            ("<", [a, b]) => BigInt::from(bits_of(a)? < bits_of(b)?),
            ("<=", [a, b]) => BigInt::from(bits_of(a)? <= bits_of(b)?),
            (">", [a, b]) => BigInt::from(bits_of(a)? > bits_of(b)?),
            (">=", [a, b]) => BigInt::from(bits_of(a)? >= bits_of(b)?),
            _ => return Err(Fault::Operator(id)),
        };
        Ok(Sample {
            site: id,
            value,
            overflow: false,
        })
    }
}

pub(super) struct Observation {
    pub exact: BigInt,
    pub site: usize,
    pub numerator: Option<(BigInt, usize)>,
}

// Aliases and muxes carry the terminal mathematical result and its source.
// A consumer asking for hardware bits cannot assume a lost carry was harmless.
#[derive(Clone)]
pub(super) struct Sample {
    site: usize,
    value: BigInt,
    overflow: bool,
}

impl Sample {
    fn exact(&self, bits: usize, signed: bool) -> BigInt {
        if self.overflow {
            self.value.clone()
        } else {
            decode(&self.value, bits, signed)
        }
    }

    fn bits(&self) -> Result<&BigInt, Fault> {
        if self.overflow {
            Err(Fault::Wrap(self.site))
        } else {
            Ok(&self.value)
        }
    }
}

#[derive(Clone, Copy)]
pub(super) enum Fault {
    Wrap(usize),
    Operator(usize),
}
