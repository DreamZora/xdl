//! Declaration-local lists and record tables. A column is a list of natural
//! numbers. No projection or transform can allocate hardware nodes.
use super::*;
use std::cell::RefCell;
use syntax::ExprKind;

#[derive(Clone)]
struct Cell {
    value: BigUint,
    at: Span,
}

#[derive(Default)]
pub(super) struct Column {
    cells: Vec<Cell>,
    // Build just the requested prefixes. A single enormous unused suffix
    // must not cause either a sum overflow or a quadratic generate loop.
    offsets: RefCell<Vec<BigUint>>,
    // Build on first lookup; record the first two matches for diagnostics.
    index: RefCell<BTreeMap<BigUint, (usize, Option<usize>)>>,
}

type Table = BTreeMap<std::rc::Rc<str>, Column>;

pub(super) enum List {
    Evaluating(Span),
    Values(Column),
    Records(Table),
}

enum Selection<'a> {
    Column(&'a Column),
    Table(&'a Table),
}

impl<'a> Selection<'a> {
    fn column(self, arg: &Expr) -> Result<&'a Column> {
        match self {
            Self::Column(column) => Ok(column),
            Self::Table(_) => Err(Error::new(
                arg.at,
                "E_CONST",
                format!("expected a list of numbers, select a column of {arg}"),
            )),
        }
    }

    fn check_rows(&self, rows: usize, op: &str, at: Span) -> Result<()> {
        let width = match self {
            Self::Table(columns) => columns.len(),
            Self::Column(_) => 1,
        };
        if rows > syntax::LIST_LIMIT / width {
            return Err(too_many_cells(op, at));
        }
        Ok(())
    }

    fn len(&self) -> usize {
        match self {
            Self::Column(column) => column.cells.len(),
            Self::Table(table) => table.values().next().expect("nonempty record").cells.len(),
        }
    }
}

fn too_many_cells(op: &str, at: Span) -> Error {
    Error::new(
        at,
        "E_LIMIT",
        format!("{op} result exceeds {} cells", syntax::LIST_LIMIT),
    )
}

pub(super) fn need_scalar(name: &str, at: Span) -> Error {
    Error::new(
        at,
        "E_CONST",
        format!("{name} is a constant collection; use $at, $len, $sum, $offset or $index"),
    )
}

impl Builder {
    pub(super) fn define_list(
        &mut self,
        name: &Name,
        tag: &str,
        entries: &[Expr],
        at: Span,
    ) -> Result<()> {
        self.lists
            .insert(name.text.clone(), List::Evaluating(name.at));
        let list = match tag {
            syntax::LIST_LITERAL => {
                let mut column = Column::default();
                for expr in entries {
                    column.cells.push(Cell {
                        value: self.natural(expr)?,
                        at: expr.at,
                    });
                }
                List::Values(column)
            }
            syntax::TABLE_LITERAL => List::Records(self.table(name, entries)?),
            "$range" => self.range(&entries[0], &entries[1], at)?,
            "$concat" => self.concat(&entries[0], &entries[1], at)?,
            "$gather" | "$filter" => self.project_rows(tag, &entries[0], &entries[1], at)?,
            "$map" => {
                let input = self.select(tag, &entries[0])?.column(&entries[0])?;
                let apply = self.mapper(&entries[1])?;
                let mut output = Column::default();
                for (row, cell) in input.cells.iter().enumerate() {
                    self.meter.step(at)?;
                    self.meter.value(&cell.value, at)?;
                    let value = apply(cell.value.clone()).map_err(|mut e| {
                        e.message
                            .push_str(&format!(" mapping {}[{row}]", entries[0]));
                        e.related(&self.design.source, cell.at)
                    })?;
                    output.cells.push(Cell { value, at: cell.at });
                }
                List::Values(output)
            }
            _ => unreachable!("collection initializer"),
        };
        self.lists.insert(name.text.clone(), list);
        Ok(())
    }

    fn table(&self, name: &Name, rows: &[Expr]) -> Result<Table> {
        let mut table = Table::new();
        for (i, row) in rows.iter().enumerate() {
            let ExprKind::Call(_, fields) = &row.kind else {
                unreachable!("record literal")
            };
            for field in fields {
                let ExprKind::Call(key, args) = &field.kind else {
                    unreachable!("named field")
                };
                let label = key.strip_prefix('=').expect("field label");
                let column = if i == 0 {
                    table.entry(label.into()).or_default()
                } else {
                    table.get_mut(label).ok_or_else(|| {
                        Error::new(
                            field.at,
                            "E_FIELD",
                            format!("unknown field {}[{i}].{label}", name.text),
                        )
                        .related(&self.design.source, rows[0].at)
                    })?
                };
                if column.cells.len() > i {
                    return Err(Error::new(
                        field.at,
                        "E_DUP",
                        format!("duplicate field {}[{i}].{label}", name.text),
                    )
                    .related(&self.design.source, column.cells[i].at));
                }
                let expr = &args[0];
                let value = self.natural(expr).map_err(|mut e| {
                    e.message
                        .push_str(&format!(" in {}[{i}].{label}", name.text));
                    e
                })?;
                column.cells.push(Cell { value, at: expr.at });
            }
            if fields.len() != table.len() {
                let (label, column) = table.iter().find(|(_, c)| c.cells.len() == i).unwrap();
                return Err(Error::new(
                    row.at,
                    "E_FIELD",
                    format!("missing field {}[{i}].{label}", name.text),
                )
                .related(&self.design.source, column.cells[0].at));
            }
        }
        Ok(table)
    }

    fn select(&self, op: &str, arg: &Expr) -> Result<Selection<'_>> {
        let ExprKind::Ref(path) = &arg.kind else {
            return Err(Error::new(
                arg.at,
                "E_CONST",
                format!("{op} expects a constant list name"),
            ));
        };
        let (name, field) = path
            .split_once('.')
            .map_or((path.as_str(), None), |(n, f)| (n, Some(f)));
        match (self.lists.get(name), field) {
            (Some(List::Values(values)), None) => Ok(Selection::Column(values)),
            (Some(List::Records(table)), None) => Ok(Selection::Table(table)),
            (Some(List::Records(table)), Some(field)) if table.contains_key(field) => {
                Ok(Selection::Column(&table[field]))
            }
            (Some(List::Evaluating(decl)), _) => Err(Error::new(
                arg.at,
                "E_CONST_CYCLE",
                format!("constant collection {name} refers to itself"),
            )
            .related(&self.design.source, *decl)),
            (Some(_), Some(_)) => Err(Error::new(
                arg.at,
                "E_FIELD",
                format!("unknown constant column {path}"),
            )),
            (None, _) => {
                let code = if self.names.contains_key(name) {
                    "E_CONST"
                } else {
                    "E_NAME"
                };
                Err(Error::new(
                    arg.at,
                    code,
                    format!("{op} expects a visible constant list, got {path}"),
                ))
            }
        }
    }

    fn range(&self, start: &Expr, end: &Expr, at: Span) -> Result<List> {
        let first = self.natural(start)?;
        let limit = self.natural(end)?;
        if limit <= first {
            return Err(
                Error::new(end.at, "E_RANGE", "$range requires start < end (exclusive)")
                    .related(&self.design.source, start.at),
            );
        }
        // Bound the difference, not the values: a short interval can begin
        // at a compile-time address wider than the host's machine word.
        let len = (limit - &first)
            .to_usize()
            .filter(|&n| n <= syntax::LIST_LIMIT)
            .ok_or_else(|| too_many_cells("$range", at))?;
        let mut cells = Vec::with_capacity(len);
        for offset in 0..len {
            self.meter.step(at)?;
            let value = &first + offset;
            self.meter.value(&value, at)?;
            cells.push(Cell { value, at });
        }
        Ok(List::Values(Column {
            cells,
            ..Column::default()
        }))
    }

    // Positions, prefix sums and lookup keys belong to one collection.
    // Preserve the original cell spans, never the source column's caches.
    fn copy_cells<'a>(&self, cells: impl Iterator<Item = &'a Cell>, at: Span) -> Result<Column> {
        let mut result = Column::default();
        for cell in cells {
            self.meter.step(at)?;
            self.meter.value(&cell.value, at)?;
            result.cells.push(cell.clone());
        }
        Ok(result)
    }

    fn concat(&self, a: &Expr, b: &Expr, at: Span) -> Result<List> {
        let left = self.select("$concat", a)?;
        let right = self.select("$concat", b)?;
        let rows = left.len() + right.len();
        let append = |x: &Column, y: &Column| self.copy_cells(x.cells.iter().chain(&y.cells), at);
        match (&left, &right) {
            (Selection::Column(x), Selection::Column(y)) => {
                left.check_rows(rows, "$concat", at)?;
                Ok(List::Values(append(x, y)?))
            }
            (Selection::Table(x), Selection::Table(y)) => {
                if !x.keys().eq(y.keys()) {
                    return Err(Error::new(
                        b.at,
                        "E_FIELD",
                        format!("$concat expects the same fields in {a} and {b}"),
                    )
                    .related(&self.design.source, a.at));
                }
                left.check_rows(rows, "$concat", at)?;
                let mut result = Table::new();
                for (label, column) in *x {
                    result.insert(label.clone(), append(column, &y[label])?);
                }
                Ok(List::Records(result))
            }
            _ => Err(Error::new(
                b.at,
                "E_CONST",
                "$concat requires two columns or two tables",
            )
            .related(&self.design.source, a.at)),
        }
    }

    fn project_rows(&self, op: &str, source: &Expr, order: &Expr, at: Span) -> Result<List> {
        let data = self.select(op, source)?;
        let indices = self.select(op, order)?.column(order)?;
        let count = indices.cells.len();
        if op == "$filter" {
            if count != data.len() {
                return Err(Error::new(
                    order.at,
                    "E_RANGE",
                    format!(
                        "$filter mask length {count} does not match {source} (length {})",
                        data.len()
                    ),
                )
                .related(&self.design.source, source.at));
            }
        } else {
            data.check_rows(count, op, at)?;
        }
        // A filter can only shrink its input. Compute the positions once so
        // every column keeps the same order, including duplicate rows.
        let mut positions = Vec::with_capacity(count);
        for (row, cell) in indices.cells.iter().enumerate() {
            self.meter.step(at)?;
            if op == "$filter" {
                if cell.value.bits() > 1 {
                    return Err(Error::new(
                        cell.at,
                        "E_RANGE",
                        format!(
                            "$filter {order}[{row}] expects 0 or 1, got {}",
                            constant::display(&cell.value)
                        ),
                    )
                    .related(&self.design.source, at));
                }
                if !cell.value.is_zero() {
                    positions.push(row);
                }
            } else {
                let Some(i) = cell.value.to_usize().filter(|&i| i < data.len()) else {
                    return Err(Error::new(
                        cell.at,
                        "E_RANGE",
                        format!(
                            "$gather {order}[{row}] index {} outside 0..{} for {source}",
                            constant::display(&cell.value),
                            data.len()
                        ),
                    )
                    .related(&self.design.source, at));
                };
                positions.push(i);
            }
        }
        if positions.is_empty() {
            return Err(
                Error::new(order.at, "E_RANGE", "$filter must retain at least one row")
                    .related(&self.design.source, at),
            );
        }
        let project =
            |column: &Column| self.copy_cells(positions.iter().map(|&i| &column.cells[i]), at);
        Ok(match data {
            Selection::Column(c) => List::Values(project(c)?),
            Selection::Table(t) => {
                let mut result = Table::new();
                for (label, column) in t {
                    result.insert(label.clone(), project(column)?);
                }
                List::Records(result)
            }
        })
    }

    fn lookup(&self, column: &Column, args: &[Expr], at: Span) -> Result<BigUint> {
        let key = self.natural(&args[1])?;
        let mut index = column.index.borrow_mut();
        if index.is_empty() {
            for (i, cell) in column.cells.iter().enumerate() {
                self.meter.step(at)?;
                self.meter.value(&cell.value, at)?;
                index
                    .entry(cell.value.clone())
                    .and_modify(|(_, second)| {
                        second.get_or_insert(i);
                    })
                    .or_insert((i, None));
            }
        }
        match index.get(&key) {
            Some((i, None)) => Ok((*i).into()),
            Some((first, Some(second))) => Err(Error::new(
                column.cells[*second].at,
                "E_DUP",
                format!(
                    "$index key {} matches {}[{first}] and {}[{second}]",
                    constant::display(&key),
                    args[0],
                    args[0],
                ),
            )
            .related(&self.design.source, column.cells[*first].at)),
            None => Err(Error::new(
                args[1].at,
                "E_RANGE",
                format!(
                    "$index key {} missing from {}",
                    constant::display(&key),
                    args[0],
                ),
            )),
        }
    }

    pub(super) fn query_list(&self, op: &str, args: &[Expr], at: Span) -> Result<BigUint> {
        let arity = if matches!(op, "$len" | "$sum") { 1 } else { 2 };
        if args.len() != arity {
            return Err(Error::new(
                at,
                "E_CALL",
                format!("{op} expects {arity} arguments, got {}", args.len()),
            ));
        }
        let selected = self.select(op, &args[0])?;
        if op == "$len" {
            return Ok(selected.len().into());
        }
        let column = selected.column(&args[0])?;
        let values = &column.cells;
        let count = match op {
            "$index" => return self.lookup(column, args, at),
            "$sum" => values.len(),
            "$at" | "$offset" => {
                let index = self.natural(&args[1])?;
                let bound = values.len() + usize::from(op == "$offset");
                let Some(i) = index.to_usize().filter(|&i| i < bound) else {
                    return Err(Error::new(
                        args[1].at,
                        "E_RANGE",
                        format!(
                            "{op} index {} outside 0..{} for {} (length {})",
                            constant::display(&index),
                            bound,
                            args[0],
                            values.len()
                        ),
                    ));
                };
                if op == "$at" {
                    return Ok(values[i].value.clone());
                }
                i
            }
            _ => unreachable!("checked list builtin"),
        };
        let mut offsets = column.offsets.borrow_mut();
        if offsets.is_empty() {
            offsets.push(BigUint::ZERO);
        }
        while offsets.len() <= count {
            let index = offsets.len() - 1;
            self.meter.step(at)?;
            let next = &offsets[index] + &values[index].value;
            self.meter.value(&next, at)?;
            offsets.push(next);
        }
        Ok(offsets[count].clone())
    }
}
