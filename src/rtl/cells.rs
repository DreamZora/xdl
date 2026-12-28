//! Emit a checked physical leaf at the original definition site. No parsing
//! of RTL, inference from comments or mutation of the logical render cache.
use super::{emit_definition, ident, Rtl};
use crate::project::Build;
use crate::{Error, Result};
use std::collections::BTreeMap;
use std::fmt::Write;

/// Prepared by the caller after validating the hardware contract. Values are
/// already checked RTL expressions, never unchecked manifest strings.
pub struct CellInstance {
    pub logical: String,
    pub cell: String,
    pub parameters: BTreeMap<String, String>,
    pub pins: BTreeMap<String, String>,
}

pub struct CellRtl {
    pub text: String,
    pub lines: BTreeMap<String, usize>,
}

fn named(text: &mut String, values: &BTreeMap<String, String>) {
    for (index, (key, value)) in values.iter().enumerate() {
        if index != 0 {
            text.push_str(", ");
        }
        write!(text, ".{}({value})", ident(key)).unwrap();
    }
}

impl Build {
    /// Keep declarations, instance names, source comments and module boundaries
    /// in the same emitter as ordinary dual RTL.
    pub fn rtl_with_cells(
        &self,
        target: &str,
        comments: bool,
        cells: &BTreeMap<String, CellInstance>,
    ) -> Result<CellRtl> {
        self.rtl_with_cell_locations(target, comments, cells, |_, _| {})
    }

    /// Report the one-based module start of each unchanged caller in the
    /// emitted text. Its logical pin coordinates remain valid within the
    /// module, even when preceding physical leaves change the line count.
    pub fn rtl_with_cell_locations(
        &self,
        target: &str,
        comments: bool,
        cells: &BTreeMap<String, CellInstance>,
        mut caller: impl FnMut(&str, usize),
    ) -> Result<CellRtl> {
        let error = |msg| Error::new(self.root().design.at, "E_BIND", msg);
        if !matches!(target, "v" | "sv") {
            return Err(error("physical cells require v or sv"));
        }
        let mut result = CellRtl {
            text: String::new(),
            lines: BTreeMap::new(),
        };
        let mut offset = 0;
        for symbol in &self.order {
            let d = &*self.output_design(symbol);
            let path = self.comment_path(d, comments);
            let Some(binding) = cells.get(symbol) else {
                let chunk = emit_definition(d, symbol, target, path, false)?;
                if !d.instances.is_empty() {
                    caller(symbol, offset + 1);
                }
                offset += chunk.lines().count();
                result.text.push_str(&chunk);
                continue;
            };
            if !d.instances.is_empty() || self.definitions.contains_key(&binding.cell) {
                return Err(error("expected a leaf and a distinct physical cell name"));
            }
            let mut rtl = Rtl {
                text: String::new(),
                sites: None,
                comments,
                aliases: None,
            };
            rtl.ports(d, symbol, path);
            offset += rtl.text.lines().count();
            result.lines.insert(symbol.clone(), offset + 1);
            write!(rtl.text, "    {}", ident(&binding.cell)).unwrap();
            if !binding.parameters.is_empty() {
                rtl.text.push_str(" #(");
                named(&mut rtl.text, &binding.parameters);
                rtl.text.push(')');
            }
            rtl.text.push_str(" physical(");
            named(&mut rtl.text, &binding.pins);
            rtl.text.push_str(");");
            if comments {
                write!(
                    rtl.text,
                    "  // xdl:{}:{} {}",
                    d.at.line, d.at.column, binding.logical
                )
                .unwrap();
            }
            rtl.text.push_str("\nendmodule\n");
            offset += 2;
            result.text.push_str(&rtl.text);
        }
        if result.lines.len() != cells.len() {
            return Err(error("unreachable physical definition"));
        }
        Ok(result)
    }
}
