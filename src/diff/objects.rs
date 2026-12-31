//! Build keys within each definition and reuse them across all logical call
//! sites. Source positions are evidence for a change, not part of its identity.
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::rc::Rc;
use xumi::ir::{Design, Op, Role};
use xumi::project::Build;
use xumi::Span;

use num_bigint::BigUint;

#[derive(Hash, PartialEq, Eq)]
struct Term {
    label: String,
    args: Vec<usize>,
}

#[derive(Default)]
struct Expressions {
    ids: HashMap<Rc<Term>, usize>,
    terms: Vec<Rc<Term>>,
}

impl Expressions {
    // Intern complete typed operations from *both* builds. Subexpression
    // sharing, temporary names and local numbering never enter comparisons.
    fn index(&mut self, d: &Design) -> Vec<usize> {
        let aliases: HashMap<_, _> = d
            .signals
            .iter()
            .filter_map(|s| match s.role {
                Role::Let { bind } => Some((&s.name, bind)),
                _ => None,
            })
            .collect();
        let mut ids: Vec<usize> = Vec::with_capacity(d.nodes.len());
        for node in &d.nodes {
            let (label, args) = match &node.op {
                Op::Ref(name) => {
                    if let Some(&id) = aliases.get(name) {
                        ids.push(ids[id]);
                        continue;
                    }
                    (name.clone(), vec![])
                }
                Op::Const(n) => (n.to_string(), vec![]),
                Op::Not(a) => ("!".into(), vec![ids[*a]]),
                Op::Mux(c, a, b) => ("mux".into(), vec![ids[*c], ids[*a], ids[*b]]),
                Op::Slice { value, low } => (format!("slice@{low}"), vec![ids[*value]]),
                Op::Binary(op, a, b) => (format!("{op:?}"), vec![ids[*a], ids[*b]]),
            };
            let term = Rc::new(Term {
                label: format!("{label}:{:?}", node.ty),
                args,
            });
            let id = *self.ids.entry(term).or_insert_with_key(|term| {
                self.terms.push(term.clone());
                self.terms.len() - 1
            });
            ids.push(id);
        }
        ids
    }

    // Limit presentation, not comparison. Walking children only for changed
    // drivers keeps both the work and the recursion bounded on shared DAGs.
    fn preview(&self, id: usize, out: &mut String) {
        let term = &self.terms[id];
        out.push_str(&term.label);
        if !term.args.is_empty() {
            out.push('(');
            for (i, &child) in term.args.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                if out.len() >= 200 {
                    out.push_str("...");
                    break;
                }
                self.preview(child, out);
            }
            out.push(')');
        }
    }

    // If two previews truncate before the differing operand, still expose
    // the first unequal terminal/operator rather than two identical snippets.
    fn difference(&self, mut a: usize, mut b: usize) -> (&str, &str) {
        loop {
            let left = &self.terms[a];
            let right = &self.terms[b];
            if left.label != right.label || left.args.len() != right.args.len() {
                return (&left.label, &right.label);
            }
            (a, b) = left
                .args
                .iter()
                .copied()
                .zip(right.args.iter().copied())
                .find(|(x, y)| x != y)
                .expect("different interned expressions");
        }
    }
}

struct Object<'a> {
    source: &'a str,
    at: Span,
    fields: Value,
    terms: Vec<(&'static str, usize)>,
    image: Option<&'a [BigUint]>,
}

impl<'a> Object<'a> {
    fn new(d: &'a Design, at: Span, fields: Value) -> Self {
        Self {
            source: &d.source,
            at,
            fields,
            terms: vec![],
            image: None,
        }
    }

    fn describe(&self, exprs: &Expressions) -> Value {
        let mut body = self.fields.clone();
        body["source"] = json!(self.source);
        body["line"] = json!(self.at.line);
        body["column"] = json!(self.at.column);
        for &(key, id) in &self.terms {
            let mut text = String::new();
            exprs.preview(id, &mut text);
            body[key] = Value::String(text);
        }
        body
    }
}

type Objects<'a> = BTreeMap<(&'static str, String), Object<'a>>;

fn inspect<'a>(d: &'a Design, exprs: &mut Expressions) -> Objects<'a> {
    let mut result = Objects::new();
    let ids = exprs.index(d);
    let mut port = 0;
    for s in &d.signals {
        if matches!(
            s.role,
            Role::InstanceOutput | Role::Let { .. } | Role::Memory { .. } | Role::Released
        ) {
            continue;
        }
        let mut ty = json!({"type":format!("{:?}",s.ty),"domain":s.domain});
        #[cfg(feature = "named-data")]
        if let Some(layout) = d.layouts.get(&s.name) {
            ty["layout"] = xumi::data_layout(layout);
        }
        let name = s.name.clone();
        #[cfg(feature = "interfaces")]
        let name = if let Some(pin) = d.interface_pins.get(&s.name) {
            ty["pin"] = json!(s.name);
            ty["interface"] = json!({"kind":pin.kind,"role":pin.role});
            pin.path.clone()
        } else {
            name
        };
        match &s.role {
            Role::Input | Role::Output { .. } => {
                ty["direction"] = json!(if matches!(s.role, Role::Input) {
                    "in"
                } else {
                    "out"
                });
                ty["order"] = json!(port);
                port += 1;
                result.insert(("port", name.clone()), Object::new(d, s.at, ty));
                if let Role::Output { drive } = s.role {
                    let mut out = Object::new(d, d.nodes[drive].at, json!({}));
                    out.terms.push(("drive", ids[drive]));
                    result.insert(("driver", name), out);
                }
            }
            Role::Reg { next, reset } => {
                let mut reg = Object::new(d, s.at, ty);
                reg.terms.push(("next", ids[*next]));
                if let Some(v) = reset {
                    reg.terms.push(("reset", ids[*v]));
                }
                result.insert(
                    (
                        if d.latch.is_some() {
                            "latch"
                        } else {
                            "register"
                        },
                        name,
                    ),
                    reg,
                );
            }
            Role::SyncLevel { source, source_at } => {
                ty["input"] = json!(source);
                result.insert(("synchronizer", name), Object::new(d, *source_at, ty));
            }
            Role::InstanceOutput | Role::Let { .. } | Role::Memory { .. } | Role::Released => {}
        }
    }
    for (name, domain) in &d.domains {
        result.insert(
            ("clock", name.clone()),
            Object::new(
                d,
                domain.at,
                json!({
                    "clock":domain.clock,"edge":format!("{:?}",domain.edge),"reset":domain.reset,
                    "active_high":domain.active_high,"mode":format!("{:?}",domain.mode)
                }),
            ),
        );
    }
    if let Some(gate) = &d.latch {
        result.insert(
            ("gate", gate.gate.clone()),
            Object::new(d, gate.at, json!({"high":gate.high})),
        );
    }
    for (name, val) in &d.parameter_values() {
        result.insert(
            ("parameter", name.clone()),
            Object::new(d, d.at, json!({"value":val.to_string()})),
        );
    }
    for m in &d.memories {
        let mut bank = Object::new(
            d,
            m.at,
            json!({
                "kind":if m.write.is_some() {"ram"} else {"rom"},
                "width":m.width,"depth":m.depth,"domain":m.domain,
                "read":format!("{:?}",m.read.mode),"port":m.read.name,"image":m.image
            }),
        );
        if m.read.mode == xumi::ir::ReadMode::Disjoint {
            bank.fields["read_domain"] = json!(m.read.domain);
        }
        #[cfg(feature = "named-data")]
        if let Some(layout) = d.layouts.get(&m.read.name) {
            bank.fields["layout"] = xumi::data_layout(layout);
        }
        bank.image = m.initial.as_deref();
        bank.terms.push(("read_address", ids[m.read.address]));
        if let Some(id) = m.read.enable {
            bank.terms.push(("read_enable", ids[id]));
        }
        if let Some(w) = &m.write {
            bank.terms.extend([
                ("write_address", ids[w.address]),
                ("data", ids[w.data]),
                ("enable", ids[w.enable]),
            ]);
            if let Some(id) = w.mask {
                bank.terms.push(("mask", ids[id]));
            }
        }
        result.insert(("memory", m.name.clone()), bank);
    }
    for inst in &d.instances {
        result.insert(
            ("instance", inst.name.clone()),
            Object::new(
                d,
                inst.at,
                json!({
                    "domains":inst.domains,"controls":inst.controls,"domain":inst.domain
                }),
            ),
        );
        for (pin, &id) in &inst.inputs {
            let mut connection = Object::new(d, d.nodes[id].at, json!({}));
            connection.terms.push(("input", ids[id]));
            result.insert(("connection", format!("{}.{pin}", inst.name)), connection);
        }
    }
    result
}

fn timing<'a>(build: &'a Build, catalog: &mut Objects<'a>) {
    if build.timing.clocks.is_empty() && build.timing.io.is_empty() {
        return;
    }
    for req in &build.timing.requirements {
        catalog.insert(
            ("requirement", format!("{}.{}", req.port, req.operand)),
            Object {
                source: &req.origin.file,
                at: req.origin.at,
                fields: json!({"frequency_hz":req.expected.hertz().to_string()}),
                terms: vec![],
                image: None,
            },
        );
    }
    for binding in &build.timing.bindings {
        let Some(first) = binding.checks.first() else {
            continue;
        };
        let path = binding
            .instance
            .strip_prefix(&build.top)
            .unwrap_or(&binding.instance)
            .trim_start_matches('.');
        let checks: BTreeSet<_> = binding
            .checks
            .iter()
            .map(|check| {
                (
                    check.period.seconds().to_string(),
                    check.waveform.as_ref().map(|w| w.to_string()),
                    &check.operand,
                )
            })
            .collect();
        catalog.insert(
            ("clock_binding", format!("{path}.{}", binding.port)),
            Object {
                source: &first.origin.file,
                at: first.origin.at,
                fields: json!({"clock":binding.root_port, "requirements":checks}),
                terms: vec![],
                image: None,
            },
        );
    }
    let report = build.timing_json();
    for (group, kind) in [("clocks", "clock_constraint"), ("io_budgets", "io_budget")] {
        for item in report[group].as_array().unwrap() {
            let mut fields = item.clone();
            let pin = item["port"].as_str().unwrap();
            let src = if group == "clocks" {
                &build.timing.clocks[pin].sources[0]
            } else {
                &build.timing.io[pin].sources[0]
            };
            let map = fields.as_object_mut().unwrap();
            map.remove("sources");
            map.remove("declared_at");
            catalog.insert(
                (kind, pin.into()),
                Object {
                    source: &src.file,
                    at: src.at,
                    fields,
                    terms: vec![],
                    image: None,
                },
            );
        }
    }
}

struct Snapshot<'a> {
    definitions: BTreeMap<&'a str, Objects<'a>>,
    calls: BTreeMap<String, &'a str>,
}

impl<'a> Snapshot<'a> {
    fn new(build: &'a Build, summary: &Value, expressions: &mut Expressions) -> Self {
        let mut definitions: BTreeMap<_, _> = build
            .definitions
            .iter()
            .map(|(key, item)| (key.as_str(), inspect(&item.design, expressions)))
            .collect();
        let root = definitions.get_mut(build.top.as_str()).unwrap();
        timing(build, root);
        for s in &build.root().design.signals {
            if let Role::Output { drive } = s.role {
                let path = Object::new(
                    &build.root().design,
                    build.root().design.nodes[drive].at,
                    summary["outputs"][&s.name].clone(),
                );
                root.insert(("latency", s.name.clone()), path);
            }
        }
        let mut calls = BTreeMap::new();
        let mut stack = vec![(String::new(), build.top.as_str())];
        while let Some((path, symbol)) = stack.pop() {
            calls.insert(path.clone(), symbol);
            for inst in &build.definitions[symbol].design.instances {
                stack.push((format!("{path}{}.", inst.name), inst.definition.as_str()));
            }
        }
        Self { definitions, calls }
    }
}

pub(super) fn compare(old: &Build, new: &Build, left: &Value, right: &Value) -> Vec<Value> {
    let mut exprs = Expressions::default();
    let a = Snapshot::new(old, left, &mut exprs);
    let b = Snapshot::new(new, right, &mut exprs);
    let empty = Objects::new();
    let mut changes = vec![];
    for prefix in a
        .calls
        .keys()
        .chain(b.calls.keys())
        .collect::<BTreeSet<_>>()
    {
        let prev = a
            .calls
            .get(prefix)
            .map_or(&empty, |name| &a.definitions[name]);
        let next = b
            .calls
            .get(prefix)
            .map_or(&empty, |name| &b.definitions[name]);
        for key in prev.keys().chain(next.keys()).collect::<BTreeSet<_>>() {
            let before = prev.get(key);
            let after = next.get(key);
            if let (Some(x), Some(y)) = (before, after) {
                if x.fields == y.fields && x.terms == y.terms && x.image == y.image {
                    continue;
                }
            }
            let mut old_side = before.map(|entry| entry.describe(&exprs));
            let mut new_side = after.map(|entry| entry.describe(&exprs));
            let mut kind = key.0;
            if let (Some(x), Some(y), Some(l), Some(r)) =
                (before, after, &mut old_side, &mut new_side)
            {
                if kind == "latency" && l["latency"] == r["latency"] {
                    kind = "depth";
                }
                if let (Some(i), Some(j)) = (x.image, y.image) {
                    if let Some(at) = i.iter().zip(j).position(|(p, q)| p != q) {
                        l["first_difference"] = json!({"address":at,"value":i[at].to_string()});
                        r["first_difference"] = json!({"address":at,"value":j[at].to_string()});
                    }
                }
                for &(name, old_id) in &x.terms {
                    if let Some(&(_, new_id)) = y.terms.iter().find(|(n, _)| *n == name) {
                        if old_id != new_id && l[name] == r[name] {
                            let (a, b) = exprs.difference(old_id, new_id);
                            let field = format!("{name}_difference");
                            l[&field] = json!(a);
                            r[&field] = json!(b);
                        }
                    }
                }
            }
            changes.push(json!({
                "kind":kind,"path":format!("{}.{prefix}{}",new.top,key.1),
                "old":old_side,"new":new_side
            }));
        }
    }
    changes
}
