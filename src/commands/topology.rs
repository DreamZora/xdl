//! Layout and runtime selection emit explicit ordinary Xumi. Neither operation
//! inspects a caller's signal declarations or gives an index implicit validity.
use super::expand::{self, Generated, Template, MAX_OUTPUT, MAX_WORK};
use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use toml::Spanned;

pub(super) const HELP: &str = "Usage: xumi topology FILE.xum LINE [--root DIR]
       xumi topology generate PLAN.toml -o FILE.xum [--root DIR] [--check] [--compile]
                            [--lib FILE]... [--library KEY=FILE]... [--library-root DIR]...
Locate a generated line (one-based), or emit Xumi from layout, index and emit tables.";

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut positional = Vec::new();
    let mut root = PathBuf::from(".");
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "generate" if positional.is_empty() => return expand::generate(args, true),
            "-h" | "--help" => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--root" => root = args.next().ok_or("missing directory after --root")?.into(),
            _ => positional.push(arg),
        }
    }
    let [path, number] = &positional[..] else {
        return Err(HELP.into());
    };
    let line = number
        .parse()
        .ok()
        .filter(|&n| n > 0)
        .ok_or_else(|| format!("E_ORIGIN: expected a positive line, got {number}"))?;
    expand::locate(Path::new(path), line, &root)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    #[serde(default)]
    layout: BTreeMap<String, Spanned<Layout>>,
    #[serde(default)]
    index: BTreeMap<String, Spanned<RuntimeIndex>>,
    emit: Vec<Spanned<Emit>>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Emit {
    role: String,
    #[serde(default)]
    coordinate: Vec<u32>,
    text: String,
    #[serde(default)]
    expr: BTreeMap<String, Expression>,
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
enum Expression {
    Bits {
        layout: String,
    },
    Columns {
        layout: String,
        row: u32,
    },
    Lsb {
        layout: String,
        row: u32,
        column: u32,
    },
    At {
        layout: String,
        row: u32,
        column: u32,
    },
    Pack {
        items: Items,
    },
    Valid {
        index: String,
        count: Count,
    },
    Select {
        index: String,
        items: Items,
        default: Option<String>,
        indent: Option<usize>,
    },
}

#[derive(Deserialize)]
#[serde(untagged, deny_unknown_fields)]
enum Count {
    Entries(u32),
    Row { layout: String, row: u32 },
}

#[derive(Deserialize)]
#[serde(untagged, deny_unknown_fields)]
enum Items {
    Expressions(Vec<String>),
    Row {
        layout: String,
        row: u32,
    },
    Positions {
        layout: String,
        coordinates: Vec<[u32; 2]>,
    },
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Layout {
    signal: String,
    lengths: Vec<u32>,
    #[serde(default = "one")]
    width: u32,
    #[serde(default = "lsb")]
    first: String,
    #[serde(default)]
    offset: u32,
    #[serde(skip)]
    starts: Vec<u32>,
}

fn one() -> u32 {
    1
}
fn lsb() -> String {
    "lsb".into()
}

impl Layout {
    fn prepare(&mut self) -> Result<(), String> {
        if self.signal.trim().is_empty() || self.width == 0 || self.lengths.is_empty() {
            return Err("E_SHAPE: expected a signal, positive width and nonempty lengths".into());
        }
        if !matches!(self.first.as_str(), "lsb" | "msb") {
            return Err(format!(
                "E_ORDER: expected lsb or msb, got {:?}",
                self.first
            ));
        }
        let overflow = "E_QUOTA: layout exceeds 32-bit bit positions";
        let mut total = 0u32;
        for (i, &length) in self.lengths.iter().enumerate() {
            if length == 0 {
                return Err(format!("E_SHAPE: row {i} expected positive static length"));
            }
            self.starts.push(total);
            total = total.checked_add(length).ok_or(overflow)?;
        }
        total
            .checked_mul(self.width)
            .and_then(|n| n.checked_add(self.offset))
            .ok_or(overflow)?;
        self.starts.push(total);
        Ok(())
    }

    fn bits(&self) -> u32 {
        self.starts.last().unwrap() * self.width
    }

    fn columns(&self, row: u32) -> Result<u32, String> {
        self.lengths.get(row as usize).copied().ok_or_else(|| {
            format!(
                "E_INDEX: row expected static 0..{}, got {row}",
                self.lengths.len() - 1
            )
        })
    }

    fn lsb(&self, row: u32, column: u32) -> Result<u32, String> {
        let length = self.columns(row)?;
        if column >= length {
            return Err(format!(
                "E_INDEX: row {row} column expected static 0..{}, got {column}",
                length - 1
            ));
        }
        let start = self.starts[row as usize] + column;
        let index = if self.first == "msb" {
            self.starts.last().unwrap() - start - 1
        } else {
            start
        };
        Ok(self.offset + index * self.width)
    }

    fn at(&self, row: u32, column: u32) -> Result<String, String> {
        let lo = self.lsb(row, column)?;
        Ok(if self.width == 1 {
            format!("bit_at({}, {lo})", self.signal)
        } else {
            format!("slice({}, {}, {lo})", self.signal, lo + self.width - 1)
        })
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RuntimeIndex {
    signal: String,
    bits: u32,
}

impl RuntimeIndex {
    fn validate(&self) -> Result<(), String> {
        if self.bits == 0 {
            return Err("E_STATIC: expected positive index width".into());
        }
        if self.signal.contains('.') || !xumi::project::valid_library_key(&self.signal) {
            return Err(format!(
                "E_SIGNAL: expected a simple signal name, got {:?}",
                self.signal
            ));
        }
        Ok(())
    }

    fn valid(&self, count: u32) -> Result<String, String> {
        if count == 0 {
            return Err("E_STATIC: expected a positive entry count".into());
        }
        if (count - 1).bit_width() > self.bits {
            return Err(format!(
                "E_INDEX: {} has {} bits for {count} entries",
                self.signal, self.bits
            ));
        }
        if count.bit_width() > self.bits {
            Ok("1".into())
        } else {
            Ok(format!("({} < {count})", self.signal))
        }
    }

    fn select(
        &self,
        mut values: Vec<String>,
        default: Option<&str>,
        indent: Option<usize>,
    ) -> Result<String, String> {
        let full = self.valid(values.len() as u32)? == "1";
        let fallback = match default {
            Some(s) if s.trim().is_empty() => {
                return Err("E_DEFAULT: expected a nonempty Xumi expression".into())
            }
            Some(s) => s.to_owned(),
            None if full => values.pop().unwrap(),
            None => {
                return Err(format!(
                    "E_DEFAULT: {} needs fallback from code {}",
                    self.signal,
                    values.len()
                ))
            }
        };
        if indent.unwrap_or_default() > MAX_OUTPUT {
            return Err("E_QUOTA: excessive continuation indentation".into());
        }
        let mut text = String::new();
        for (i, value) in values.iter().enumerate() {
            if let Some(n) = indent {
                writeln!(text, "({} == {i}) ? {value} :", self.signal).unwrap();
                text.extend(std::iter::repeat_n(' ', n));
            } else {
                write!(text, "{} == {i} ? {value} : ", self.signal).unwrap();
            }
            if text.len() > MAX_OUTPUT {
                return Err("E_QUOTA: selector exceeds output budget".into());
            }
        }
        text.push_str(&fallback);
        Ok(text)
    }
}

fn pack(values: &[String]) -> String {
    if values.len() == 1 {
        return values[0].clone();
    }
    let (low, high) = values.split_at(values.len() / 2);
    format!("cat({}, {})", pack(high), pack(low))
}

impl Plan {
    fn layout(&self, key: &str) -> Result<&Layout, String> {
        self.layout
            .get(key)
            .map(Spanned::get_ref)
            .ok_or_else(|| format!("E_SHAPE: unknown layout {key:?}"))
    }

    fn index(&self, key: &str) -> Result<&RuntimeIndex, String> {
        self.index
            .get(key)
            .map(Spanned::get_ref)
            .ok_or_else(|| format!("E_INDEX: unknown runtime index {key:?}"))
    }

    fn items(&self, items: &Items) -> Result<Vec<String>, String> {
        let mut values = Vec::new();
        let mut bytes = 0;
        let mut push = |value: String| {
            bytes += value.len();
            if values.len() >= MAX_WORK || bytes > MAX_OUTPUT {
                return Err("E_QUOTA: entry list exceeds output budget");
            }
            if value.trim().is_empty() {
                return Err("E_SHAPE: expected nonempty Xumi expressions");
            }
            values.push(value);
            Ok(())
        };
        match items {
            Items::Expressions(entries) => {
                for value in entries {
                    push(value.clone())?;
                }
            }
            Items::Row { layout, row } => {
                let shape = self.layout(layout)?;
                for i in 0..shape.columns(*row)? {
                    push(shape.at(*row, i)?)?;
                }
            }
            Items::Positions {
                layout,
                coordinates,
            } => {
                let shape = self.layout(layout)?;
                for &[row, column] in coordinates {
                    push(shape.at(row, column)?)?;
                }
            }
        }
        if values.is_empty() {
            return Err("E_SHAPE: expected at least one expression".into());
        }
        Ok(values)
    }

    fn expression(&self, expr: &Expression) -> Result<String, String> {
        match expr {
            Expression::Bits { layout } => Ok(self.layout(layout)?.bits().to_string()),
            Expression::Columns { layout, row } => {
                Ok(self.layout(layout)?.columns(*row)?.to_string())
            }
            Expression::Lsb {
                layout,
                row,
                column,
            } => Ok(self.layout(layout)?.lsb(*row, *column)?.to_string()),
            Expression::At {
                layout,
                row,
                column,
            } => self.layout(layout)?.at(*row, *column),
            Expression::Pack { items } => Ok(pack(&self.items(items)?)),
            Expression::Valid { index, count } => {
                let n = match count {
                    Count::Entries(n) => *n,
                    Count::Row { layout, row } => self.layout(layout)?.columns(*row)?,
                };
                self.index(index)?.valid(n)
            }
            Expression::Select {
                index,
                items,
                default,
                indent,
            } => self
                .index(index)?
                .select(self.items(items)?, default.as_deref(), *indent),
        }
    }

    fn block(&self, block: &Emit) -> Result<String, String> {
        let mut used = BTreeSet::new();
        let mut text = String::new();
        let mut rest = block.text.as_str();
        while let Some((prefix, tail)) = rest.split_once("${") {
            let (key, suffix) = tail
                .split_once('}')
                .ok_or("E_TEMPLATE: malformed interpolation")?;
            let expr = block
                .expr
                .get(key)
                .ok_or_else(|| format!("E_TEMPLATE: unknown expression {key:?}"))?;
            used.insert(key);
            text.push_str(prefix);
            text.push_str(&self.expression(expr)?);
            if text.len() > MAX_OUTPUT {
                return Err("E_QUOTA: block exceeds output budget".into());
            }
            rest = suffix;
        }
        if let Some(key) = block.expr.keys().find(|k| !used.contains(k.as_str())) {
            return Err(format!("E_TEMPLATE: unused expression {key:?}"));
        }
        text.push_str(rest);
        Ok(text)
    }
}

pub(super) fn render(input: &Template) -> Result<Generated, String> {
    let path = &input.name;
    let mut plan: Plan =
        toml::from_str(&input.text).map_err(|e| format!("{path}: E_SHAPE: {e}"))?;
    let locations: Vec<_> = input.text.match_indices('\n').map(|(n, _)| n).collect();
    let line = |byte: usize| locations.partition_point(|&n| n < byte) + 1;
    for shape in plan.layout.values_mut() {
        shape
            .get_mut()
            .prepare()
            .map_err(|e| format!("{path}:{}: {e}", line(shape.span().start)))?;
    }
    for index in plan.index.values() {
        index
            .get_ref()
            .validate()
            .map_err(|e| format!("{path}:{}: {e}", line(index.span().start)))?;
    }
    if plan.emit.is_empty() {
        return Err(format!(
            "{path}: E_ORIGIN: expected at least one emit block"
        ));
    }
    let mut seen = BTreeSet::new();
    let mut out = Generated::new(input, None);
    for span in &plan.emit {
        let n = line(span.span().start);
        let entry = span.get_ref();
        if !seen.insert((&entry.role, &entry.coordinate)) {
            return Err(format!(
                "{path}:{n}: E_DUPLICATE: already emitted {}{:?}",
                entry.role, entry.coordinate
            ));
        }
        let text = plan.block(entry).map_err(|e| format!("{path}:{n}: {e}"))?;
        out.emit(n, entry.role.clone(), None, entry.coordinate.clone(), &text)
            .map_err(|e| format!("{path}:{n}: {e}"))?;
    }
    Ok(out)
}
