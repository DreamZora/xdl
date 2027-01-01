//! Bind one physical configuration field to each logical row. Evaluation
//! keeps fields symbolic: a mux selects an actual subtable, not a guessed LUT.
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet, VecDeque};

#[derive(Deserialize, Serialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
pub(super) enum Node {
    Table {
        name: String,
        address: Vec<String>,
        offsets: Option<Vec<u32>>,
        start: Option<u32>,
    },
    Mux {
        name: String,
        select: String,
        low: String,
        high: String,
    },
    Not {
        name: String,
        input: String,
    },
    Xor {
        name: String,
        left: String,
        right: String,
    },
}

impl Node {
    pub(super) fn name(&self) -> &str {
        match self {
            Self::Table { name, .. }
            | Self::Mux { name, .. }
            | Self::Not { name, .. }
            | Self::Xor { name, .. } => name,
        }
    }

    fn sources(&self) -> Vec<&str> {
        match self {
            Self::Table { address, .. } => address.iter().map(String::as_str).collect(),
            Self::Mux {
                select, low, high, ..
            } => vec![select, low, high],
            Self::Not { input, .. } => vec![input],
            Self::Xor { left, right, .. } => vec![left, right],
        }
    }
}

#[derive(Clone, Copy)]
pub(super) struct Field {
    pub offset: u32,
    pub invert: bool,
}

#[derive(Clone, Copy)]
enum Term {
    Pin(bool),
    Field(Field),
}

impl Term {
    fn pin(self, node: &str) -> Result<bool, String> {
        match self {
            Self::Pin(value) => Ok(value),
            Self::Field(_) => Err(format!(
                "{node}: selector or address depends on configuration"
            )),
        }
    }

    fn not(self) -> Self {
        match self {
            Self::Pin(value) => Self::Pin(!value),
            Self::Field(field) => Self::Field(Field {
                invert: !field.invert,
                ..field
            }),
        }
    }
}

// Budget memory for both the precomputed mode and its physical instances.
// The bound applies to expanded rows, not to an allowlist of arities.
pub(super) struct Budget {
    fields: usize,
    operations: usize,
}

impl Budget {
    pub fn new() -> Self {
        Self {
            fields: 4 * 1024 * 1024,
            operations: 64 * 1024 * 1024,
        }
    }

    pub fn charge(&mut self, count: usize) -> Result<(), String> {
        self.fields = self
            .fields
            .checked_sub(count)
            .ok_or("expanded field budget exceeded")?;
        Ok(())
    }
}

pub(super) fn rows(arity: usize) -> Result<usize, String> {
    (0..arity).try_fold(1usize, |n, _| {
        n.checked_mul(2)
            .filter(|&size| size <= 4 * 1024 * 1024)
            .ok_or_else(|| format!("dense table for {arity} inputs exceeds row budget"))
    })
}

pub(super) fn table_offsets(
    address: &[String],
    offsets: Option<&[u32]>,
    start: Option<u32>,
) -> Result<Vec<u32>, String> {
    let count = rows(address.len())?;
    match (offsets, start) {
        (Some(values), None) if values.len() == count => Ok(values.to_vec()),
        (Some(values), None) => Err(format!("expected {count} offsets, got {}", values.len())),
        (None, Some(first)) => (0..count as u32)
            .map(|i| {
                first
                    .checked_add(i)
                    .ok_or_else(|| "table offset overflow".to_string())
            })
            .collect(),
        _ => Err("table needs exactly one of offsets or start".into()),
    }
}

struct Step<'a> {
    node: &'a Node,
    sources: Vec<usize>,
    offsets: Vec<u32>,
}

impl Step<'_> {
    fn evaluate(&self, values: &[Term]) -> Result<Term, String> {
        let source = |i: usize| values[self.sources[i]];
        let name = self.node.name();
        Ok(match self.node {
            Node::Table { .. } => {
                let mut address = 0;
                for &i in self.sources.iter().rev() {
                    address = address * 2 + usize::from(values[i].pin(name)?);
                }
                Term::Field(Field {
                    offset: self.offsets[address],
                    invert: false,
                })
            }
            Node::Mux { .. } => {
                if source(0).pin(name)? {
                    source(2)
                } else {
                    source(1)
                }
            }
            Node::Not { .. } => source(0).not(),
            Node::Xor { .. } => match (source(0), source(1)) {
                (Term::Pin(true), x) | (x, Term::Pin(true)) => x.not(),
                (Term::Pin(false), x) | (x, Term::Pin(false)) => x,
                _ => return Err(format!("{name}: xor combines independent fields")),
            },
        })
    }
}

pub(super) fn lower(
    inputs: &[String],
    output: &str,
    nodes: &[Node],
    result: &str,
    budget: &mut Budget,
    alias: &dyn Fn(u32) -> String,
) -> Result<Vec<Field>, String> {
    let count = rows(inputs.len())?;
    budget.charge(count)?;
    let mut ids: HashMap<_, _> = inputs
        .iter()
        .enumerate()
        .map(|(i, s)| (s.as_str(), i))
        .collect();
    let first = inputs.len();
    for (i, node) in nodes.iter().enumerate() {
        let name = node.name();
        super::check_name("node", name)?;
        if name == output || ids.insert(name, first + i).is_some() {
            return Err(format!("duplicate local name {name:?}"));
        }
    }
    let target = *ids
        .get(result)
        .ok_or_else(|| format!("unknown result {result:?}"))?;
    let mut steps = Vec::new();
    let mut reverse = vec![Vec::new(); nodes.len()];
    let mut pending = vec![0; nodes.len()];
    let mut work = first + nodes.len();
    let mut total = 0;
    for (i, node) in nodes.iter().enumerate() {
        let mut sources = Vec::new();
        for name in node.sources() {
            let &id = ids
                .get(name)
                .ok_or_else(|| format!("{}: unknown source {name:?}", node.name()))?;
            if id >= first {
                pending[i] += 1;
                reverse[id - first].push(i);
            }
            sources.push(id);
        }
        work += sources.len();
        let mut offsets = vec![];
        if let Node::Table {
            address,
            offsets: given,
            start,
            ..
        } = node
        {
            total += rows(address.len())?;
            if total > count {
                return Err(format!(
                    "{}: more table rows than {count} logical rows",
                    node.name()
                ));
            }
            offsets = table_offsets(address, given.as_deref(), *start)
                .map_err(|err| format!("{}: {err}", node.name()))?;
        }
        steps.push(Step {
            node,
            sources,
            offsets,
        });
    }

    // Order all records, including declarations not reached by the output.
    let mut queue: VecDeque<_> = (0..nodes.len()).filter(|&i| pending[i] == 0).collect();
    let mut order = Vec::new();
    while let Some(i) = queue.pop_front() {
        order.push(i);
        for &child in &reverse[i] {
            pending[child] -= 1;
            if pending[child] == 0 {
                queue.push_back(child);
            }
        }
    }
    if let Some(i) = pending.iter().position(|&n| n != 0) {
        return Err(format!("cycle in local function at {}", nodes[i].name()));
    }
    let mut used = vec![false; ids.len()];
    used[target] = true;
    for &i in order.iter().rev() {
        if !used[first + i] {
            return Err(format!("unused node {:?}", nodes[i].name()));
        }
        for &source in &steps[i].sources {
            used[source] = true;
        }
    }
    if total != count {
        return Err(format!(
            "expected {count} independent table rows, got {total}"
        ));
    }

    budget.operations = budget
        .operations
        .checked_sub(count.saturating_mul(work))
        .ok_or("local function evaluation budget exceeded")?;
    let mut values = vec![Term::Pin(false); ids.len()];
    let mut fields = Vec::with_capacity(count);
    let mut seen = HashSet::new();
    for row in 0..count {
        for (i, value) in values[..first].iter_mut().enumerate() {
            *value = Term::Pin((row >> i) & 1 != 0);
        }
        for &i in &order {
            values[first + i] = steps[i].evaluate(&values)?;
        }
        let Term::Field(field) = values[target] else {
            return Err(format!("row {row}: no programmable field"));
        };
        if !seen.insert(field.offset) {
            return Err(format!(
                "logical row {row}: aliased parameter offset {}{}",
                field.offset,
                alias(field.offset)
            ));
        }
        fields.push(field);
    }
    Ok(fields)
}
