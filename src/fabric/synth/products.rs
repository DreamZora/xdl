//! Match checked word operations before bit-level decomposition. A cover
//! replaces a cone, not its users: a tapped product or pre-sum stays live.
use super::{bus, Cell, Circuit, Clock, Net, Network, Word};
use crate::fabric::description::products::{Cascade, Shape};
use crate::ir::{Bin, Design, Edge, Id, Op, ResetMode, Role, Signal};
use std::collections::{BTreeMap, BTreeSet, HashMap};

#[derive(PartialEq)]
enum Addend {
    Word(Id),
    Direct(Box<Binding>),
}

#[derive(PartialEq)]
pub(super) struct Binding {
    kind: String,
    a: Id,
    b: Id,
    low_bits: Option<usize>,
    pre_add: Option<Id>,
    addend: Option<Addend>,
}

impl Binding {
    fn reserve(&self, available: &mut HashMap<&str, usize>, needed: &mut [bool]) {
        *available.get_mut(self.kind.as_str()).unwrap() -= 1;
        needed[self.a] = true;
        needed[self.b] = true;
        if let Some(d) = self.pre_add {
            needed[d] = true;
        }
        match &self.addend {
            Some(Addend::Word(c)) => needed[*c] = true,
            Some(Addend::Direct(source)) => source.reserve(available, needed),
            None => (),
        }
    }

    fn cell(&self, name: String, values: &[Word], result: &[Net], logic: &mut Network) -> Cell {
        let mut inputs: BTreeMap<_, _> = bus("A", &values[self.a])
            .chain(bus("B", &values[self.b]))
            .collect();
        if let Some(d) = self.pre_add {
            inputs.extend(bus("D", &values[d]));
        }
        match &self.addend {
            Some(Addend::Word(c)) => inputs.extend(bus("C", &values[*c])),
            Some(Addend::Direct(source)) => {
                let links = source.combinational(format!("{name}$link"), values, logic);
                inputs.extend(bus("C", &links));
            }
            None => (),
        }
        Cell {
            name,
            kind: self.kind.clone(),
            inputs,
            outputs: bus("Q", result).collect(),
            params: vec![],
        }
    }

    fn combinational(&self, name: String, values: &[Word], logic: &mut Network) -> Word {
        let width = self
            .low_bits
            .unwrap_or(values[self.a].len() + values[self.b].len());
        let result = logic.word(width);
        let cell = self.cell(name, values, &result, logic);
        logic.cells.push(cell);
        result
    }

    pub fn emit(&self, id: Id, values: &[Word], logic: &mut Network) -> Word {
        self.combinational(format!("$product{id}"), values, logic)
    }
}

#[derive(PartialEq)]
pub(super) struct State {
    binding: Binding,
    enable: Id,
}

impl State {
    pub fn emit(&self, name: &str, clock: Clock, q: &[Net], values: &[Word], logic: &mut Network) {
        // Q is the original state word, allocated before evaluating any
        // fan-in. The hard register replaces the existing edge, not its D.
        let mut cell = self.binding.cell(name.into(), values, q, logic);
        cell.inputs.insert("CLK".into(), clock.pin);
        cell.inputs.insert("EN".into(), values[self.enable][0]);
        cell.inputs.insert(
            "CLEAR".into(),
            clock.reset.expect("matched synchronous clear"),
        );
        logic.cells.push(cell);
    }
}

#[derive(Default, PartialEq)]
pub(super) struct Plan {
    pub bindings: BTreeMap<Id, Binding>,
    pub states: BTreeMap<String, State>,
    pub unused_registers: BTreeSet<String>,
    pub needed: Vec<bool>,
}

impl Plan {
    fn empty(&self) -> bool {
        self.bindings.is_empty() && self.states.is_empty()
    }

    fn lanes(&self) -> impl Iterator<Item = &Binding> {
        self.bindings
            .values()
            .chain(self.states.values().map(|s| &s.binding))
    }
}

#[derive(Clone, Copy)]
struct Policy {
    pre: bool,
    post: bool,
    low_bits: bool,
    only: Option<Bin>,
    register: bool,
    cascade: bool,
    reverse: bool,
    defer: Option<Id>,
}

struct Matcher<'a> {
    design: &'a Design,
    lets: &'a HashMap<&'a str, Id>,
    origin: Vec<Id>,
    zero_msb: Vec<bool>,
    roots: Vec<bool>,
    unused_registers: BTreeSet<String>,
}

// Do not reserve a scarce chain for feedback that disappears when the
// mapped circuit is pruned. A reached register makes both its next word
// and its reset value necessary. Mark it before following the back edge.
fn unused_registers(design: &Design, lets: &HashMap<&str, Id>, roots: &[bool]) -> BTreeSet<String> {
    let mut registers: HashMap<_, _> = design
        .signals
        .iter()
        .filter_map(|s| {
            if let Role::Reg { next, reset } = s.role {
                Some((s.name.as_str(), (next, reset)))
            } else {
                None
            }
        })
        .collect();
    if registers.is_empty() {
        return BTreeSet::new();
    }
    let mut pending: Vec<_> = roots
        .iter()
        .enumerate()
        .filter_map(|(id, &keep)| keep.then_some(id))
        .collect();
    // A synchronizer can name a register directly, without a Ref node.
    for s in &design.signals {
        if let Role::SyncLevel { source, .. } = &s.role {
            if let Some((next, reset)) = registers.remove(source.as_str()) {
                pending.push(next);
                pending.extend(reset);
            }
        }
    }
    let mut seen = vec![false; roots.len()];
    while let Some(id) = pending.pop() {
        if std::mem::replace(&mut seen[id], true) {
            continue;
        }
        let op = &design.nodes[id].op;
        pending.extend(op.operands());
        if let Op::Ref(name) = op {
            if let Some(&bind) = lets.get(name.as_str()) {
                pending.push(bind);
            } else if let Some((next, reset)) = registers.remove(name.as_str()) {
                pending.push(next);
                pending.extend(reset);
            }
        }
    }
    registers.into_keys().map(str::to_owned).collect()
}

impl<'a> Matcher<'a> {
    fn new(design: &'a Design, lets: &'a HashMap<&'a str, Id>) -> Self {
        let mut roots = vec![false; design.nodes.len()];
        for s in &design.signals {
            match &s.role {
                Role::Output { drive } => roots[*drive] = true,
                Role::SyncLevel { source, .. } => {
                    if let Some(&bind) = lets.get(source.as_str()) {
                        roots[bind] = true;
                    }
                }
                _ => (),
            }
        }
        for m in &design.memories {
            roots[m.read.address] = true;
            if let Some(id) = m.read.enable {
                roots[id] = true;
            }
            if let Some(w) = &m.write {
                roots[w.address] = true;
                roots[w.data] = true;
                roots[w.enable] = true;
                if let Some(id) = w.mask {
                    roots[id] = true;
                }
            }
        }
        let mut origin = Vec::<Id>::with_capacity(roots.len());
        let mut zero_msb = Vec::<bool>::with_capacity(roots.len());
        for (id, node) in design.nodes.iter().enumerate() {
            let (source, zero) = match &node.op {
                Op::Ref(name) => lets
                    .get(name.as_str())
                    .map_or((id, false), |&bind| (origin[bind], zero_msb[bind])),
                Op::Const(word) => (id, !word.bit((node.ty.width() - 1) as u64)),
                Op::Binary(Bin::Cat, high, _) => (id, zero_msb[*high]),
                _ => (id, false),
            };
            origin.push(source);
            zero_msb.push(zero);
        }
        Self {
            design,
            lets,
            origin,
            zero_msb,
            unused_registers: unused_registers(design, lets, &roots),
            roots,
        }
    }

    // Both adders wrap at the declared operand width. A carry-preserving
    // addition may still feed a separate multiplier, but is never absorbed.
    fn sum(&self, id: Id) -> Option<(Id, Id)> {
        match self.design.nodes[self.origin[id]].op {
            Op::Binary(Bin::AddWrap, x, y) => Some((x, y)),
            _ => None,
        }
    }

    fn product(
        &self,
        id: Id,
        addend: Option<Id>,
        feedback: Option<bool>,
        cascade: Option<Cascade>,
        policy: Policy,
        available: &HashMap<&str, usize>,
    ) -> Option<Binding> {
        let nodes = &self.design.nodes;
        // Bind only the slice node, not its producer. Any additional use
        // of the full word still traverses and reserves its own driver.
        let node = &nodes[self.origin[id]];
        let (product, low_bits) = match node.op {
            Op::Slice { value, low: 0 }
                if policy.low_bits
                    && feedback.is_none()
                    && addend.is_none()
                    && cascade.is_none() =>
            {
                (&nodes[self.origin[value]], Some(node.ty.width()))
            }
            _ => (node, None),
        };
        let Op::Binary(op @ (Bin::UMul | Bin::SMul), x, y) = product.op else {
            return None;
        };
        if policy.only.is_some_and(|wanted| wanted != op) {
            return None;
        }
        let signed = op == Bin::SMul;
        for fold in [true, false] {
            for (left, b) in [(x, y), (y, x)] {
                let (a, pre_add) = if fold {
                    let Some((a, d)) = self.sum(left).filter(|_| policy.pre && low_bits.is_none())
                    else {
                        continue;
                    };
                    (a, Some(d))
                } else {
                    (left, None)
                };
                // A known zero sign bit is the sole case where changing an
                // operand's interpretation leaves its integer value intact.
                for (signed_a, signed_b) in [
                    (signed, signed),
                    (!signed, signed),
                    (signed, !signed),
                    (!signed, !signed),
                ] {
                    if signed_a != signed && !self.zero_msb[left]
                        || signed_b != signed && !self.zero_msb[b]
                    {
                        continue;
                    }
                    let kind = Shape {
                        a: nodes[a].ty.width(),
                        b: nodes[b].ty.width(),
                        signed_a,
                        signed_b,
                        low_bits,
                        pre_add: pre_add.is_some(),
                        addend: addend.is_some(),
                        feedback,
                        cascade,
                    }
                    .kind();
                    if available.get(kind.as_str()).is_some_and(|&n| n > 0) {
                        return Some(Binding {
                            kind,
                            a,
                            b,
                            low_bits,
                            pre_add,
                            addend: addend.map(Addend::Word),
                        });
                    }
                }
            }
        }
        None
    }

    fn arithmetic(
        &self,
        id: Id,
        feedback: Option<bool>,
        policy: Policy,
        available: &HashMap<&str, usize>,
    ) -> Option<Binding> {
        if let Some((x, y)) = self.sum(id).filter(|_| policy.post) {
            if policy.cascade {
                let mut pairs = [(x, y), (y, x)];
                if policy.reverse {
                    pairs.reverse();
                }
                for (first, second) in pairs {
                    // Reserve both distinct sites atomically, only after
                    // both sides of this exact-width sum matched.
                    let Some(source) = self.product(
                        first,
                        None,
                        None,
                        Some(Cascade::DirectOut),
                        policy,
                        available,
                    ) else {
                        continue;
                    };
                    if let Some(mut sink) = self.product(
                        second,
                        Some(first),
                        feedback,
                        Some(Cascade::DirectIn),
                        policy,
                        available,
                    ) {
                        sink.addend = Some(Addend::Direct(Box::new(source)));
                        return Some(sink);
                    }
                }
            }
            return self
                .product(x, Some(y), feedback, None, policy, available)
                .or_else(|| self.product(y, Some(x), feedback, None, policy, available));
        }
        self.product(id, None, feedback, None, policy, available)
    }

    fn state(
        &self,
        signal: &Signal,
        policy: Policy,
        available: &HashMap<&str, usize>,
    ) -> Option<State> {
        let Role::Reg {
            next,
            reset: Some(reset),
        } = signal.role
        else {
            return None;
        };
        let domain = &self.design.domains[signal.domain.as_deref()?];
        let operation = |id: Id| &self.design.nodes[self.origin[id]].op;
        if domain.edge != Edge::Rising
            || domain.mode != ResetMode::Sync
            || domain.reset.is_none()
            || !matches!(operation(reset), Op::Const(n) if n.bits() == 0)
        {
            return None;
        }
        let &Op::Mux(enable, update, hold) = operation(next) else {
            return None;
        };
        let previous = |id| matches!(operation(id), Op::Ref(name) if name == &signal.name);
        if !previous(hold) {
            return None;
        }
        let (term, feedback) = match self.sum(update) {
            Some((a, b)) if previous(a) => (b, true),
            Some((a, b)) if previous(b) => (a, true),
            _ => (update, false),
        };
        let binding = self.arithmetic(term, Some(feedback), policy, available)?;
        Some(State { binding, enable })
    }

    fn plan(&self, modes: &HashMap<&str, usize>, policy: Policy) -> Plan {
        let mut available = modes.clone();
        let mut needed = self.roots.clone();
        let mut bindings = BTreeMap::new();
        let mut states = BTreeMap::new();
        for signal in &self.design.signals {
            let Role::Reg { next, reset } = signal.role else {
                continue;
            };
            if self.unused_registers.contains(&signal.name) {
                continue;
            }
            if policy.register {
                if let Some(state) = self.state(signal, policy, &available) {
                    state.binding.reserve(&mut available, &mut needed);
                    needed[state.enable] = true;
                    states.insert(signal.name.clone(), state);
                    continue;
                }
            }
            needed[next] = true;
            if let Some(id) = reset {
                needed[id] = true;
            }
        }
        for (id, node) in self.design.nodes.iter().enumerate().rev() {
            if !needed[id] {
                continue;
            }
            let selected = match node.op {
                Op::Slice { low: 0, .. } if policy.low_bits && policy.defer != Some(id) => {
                    self.product(id, None, None, None, policy, &available)
                }
                Op::Binary(Bin::AddWrap | Bin::UMul | Bin::SMul, _, _)
                    if policy.defer != Some(id) =>
                {
                    self.arithmetic(id, None, policy, &available)
                }
                _ => None,
            };
            if let Some(binding) = selected {
                binding.reserve(&mut available, &mut needed);
                bindings.insert(id, binding);
            } else {
                for input in node.op.operands() {
                    needed[input] = true;
                }
                if let Op::Ref(name) = &node.op {
                    if let Some(&bind) = self.lets.get(name.as_str()) {
                        needed[bind] = true;
                    }
                }
            }
        }
        Plan {
            bindings,
            states,
            unused_registers: self.unused_registers.clone(),
            needed,
        }
    }
}

pub(super) fn covers(
    design: &Design,
    lets: &HashMap<&str, Id>,
    modes: &HashMap<&str, usize>,
    mut lower: impl FnMut(&Plan) -> Result<Vec<(String, Circuit)>, String>,
) -> Result<Vec<(String, Circuit)>, String> {
    let matcher = Matcher::new(design, lets);
    let full = Policy {
        pre: true,
        post: true,
        low_bits: modes
            .keys()
            .any(|k| k.starts_with("product:") && k.contains("+low")),
        only: None,
        register: modes.keys().any(|k| k.starts_with("clocked_product:")),
        cascade: modes.keys().any(|k| k.ends_with("+direct_in")),
        reverse: false,
        defer: None,
    };
    let hard = matcher.plan(modes, full);
    if hard.empty() {
        return lower(&Plan::default());
    }
    let fused = hard
        .lanes()
        .any(|b| b.pre_add.is_some() || b.addend.is_some());
    let direct = hard
        .lanes()
        .any(|b| matches!(b.addend, Some(Addend::Direct(_))));
    let clocked = !hard.states.is_empty();
    let sliced = hard.lanes().any(|b| b.low_bits.is_some());
    // Offer one bounded swap when a later and earlier product can use
    // the same scarce mode. Look at each uncovered product at most once.
    let mut competing = BTreeSet::new();
    for (id, node) in design.nodes.iter().enumerate() {
        if hard.needed[id]
            && (matches!(node.op, Op::Binary(Bin::UMul | Bin::SMul, _, _))
                || full.low_bits && matches!(node.op, Op::Slice { low: 0, .. }))
            && !hard.bindings.contains_key(&id)
        {
            if let Some(b) = matcher.product(id, None, None, None, full, modes) {
                competing.insert(b.kind);
            }
        }
    }
    let deferred = hard
        .bindings
        .iter()
        .rev()
        .find_map(|(&id, binding)| competing.contains(&binding.kind).then_some(id));
    let mut plans = vec![("product", hard)];
    let mut push = |label: &'static str, policy: Policy| {
        let plan = matcher.plan(modes, policy);
        if !plan.empty() && !plans.iter().any(|(_, p)| *p == plan) {
            plans.push((label, plan));
        }
    };
    if sliced {
        // A narrow site may be unreachable or share a selector with
        // another lane. Preserve the original full-word alternative.
        push(
            "full",
            Policy {
                low_bits: false,
                ..full
            },
        );
    }
    if direct {
        push(
            "reverse",
            Policy {
                reverse: true,
                ..full
            },
        );
        push(
            "parallel",
            Policy {
                cascade: false,
                ..full
            },
        );
    }
    if clocked {
        push(
            "external",
            Policy {
                register: false,
                ..full
            },
        );
        if direct {
            push(
                "external-parallel",
                Policy {
                    register: false,
                    cascade: false,
                    ..full
                },
            );
        }
    }
    let logic = modes
        .keys()
        .any(|k| *k == "lut" || k.starts_with("truth:") || k.starts_with("table_tree:"));
    if logic {
        if deferred.is_some() {
            push(
                "alternate",
                Policy {
                    defer: deferred,
                    ..full
                },
            );
        }
        // Each policy changes which cones are replaced, not the semantics
        // or routing constraints. Keep alternatives for contested modes.
        let mixed = [Bin::SMul, Bin::UMul].into_iter().all(|op| {
            design
                .nodes
                .iter()
                .any(|n| matches!(n.op, Op::Binary(bin, _, _) if bin == op))
        });
        for (label, pre, post, only) in [
            ("pre", true, false, None),
            ("post", false, true, None),
            ("multiply", false, false, None),
            // Shared sign controls may leave room for just one of the
            // two interpretations. Move the other to general logic.
            ("signed", true, true, Some(Bin::SMul)),
            ("unsigned", true, true, Some(Bin::UMul)),
        ] {
            if only.is_some() && !mixed || only.is_none() && !fused {
                continue;
            }
            push(
                label,
                Policy {
                    pre,
                    post,
                    only,
                    ..full
                },
            );
        }
        plans.push(("logic", Plan::default()));
    }

    let mut covers = Vec::new();
    let mut failure = None;
    for (label, plan) in plans {
        match lower(&plan) {
            Ok(candidates) => covers.extend(
                candidates
                    .into_iter()
                    .map(|(kind, c)| (format!("{label}-{kind}"), c)),
            ),
            Err(error) => {
                failure.get_or_insert(error);
            }
        }
    }
    if covers.is_empty() {
        Err(failure.expect("at least one product plan"))
    } else {
        Ok(covers)
    }
}
