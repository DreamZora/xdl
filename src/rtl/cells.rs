//! Emit a checked physical leaf at the original definition site. No parsing
//! of RTL or inference from comments. Physical replacements are never cached.
use super::{emit_definition, ident, Rtl};
use crate::project::Build;
use crate::{Error, Result};
use std::collections::{BTreeMap, BTreeSet};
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
                let start = offset + 1;
                self.with_rendered(symbol, target, comments, false, false, |chunk| {
                    offset += chunk.text.lines().count();
                    result.text.push_str(&chunk.text);
                })?;
                // Call user code only after releasing the render lock.
                if !d.instances.is_empty() {
                    caller(symbol, start);
                }
                continue;
            };
            if !d.instances.is_empty() || self.definitions.contains_key(&binding.cell) {
                return Err(error("expected a leaf and a distinct physical cell name"));
            }
            let line = append_cell(&mut result.text, &mut offset, d, symbol, path, binding);
            result.lines.insert(symbol.clone(), line);
        }
        if result.lines.len() != cells.len() {
            return Err(error("unreachable physical definition"));
        }
        Ok(result)
    }
}

fn append_cell(
    text: &mut String,
    offset: &mut usize,
    d: &crate::ir::Design,
    symbol: &str,
    path: Option<&str>,
    binding: &CellInstance,
) -> usize {
    let comments = path.is_some();
    let mut rtl = Rtl {
        text: String::new(),
        sites: None,
        comments,
        aliases: None,
    };
    rtl.ports(d, symbol, path);
    *offset += rtl.text.lines().count();
    let binding_line = *offset + 1;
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
            "  // xumi:{}:{} {}",
            d.at.line, d.at.column, binding.logical
        )
        .unwrap();
    }
    rtl.text.push_str("\nendmodule\n");
    *offset += 2;
    text.push_str(&rtl.text);
    binding_line
}

/// Physical symbols along the selected path may differ from the shared
/// logical symbols. The instance names and all off-path edges stay intact.
pub struct InstanceRtl {
    pub text: String,
    pub binding_line: usize,
    pub symbols: BTreeMap<String, String>,
    pub bound_connections: serde_json::Value,
}

impl Build {
    /// Bind exactly one checked leaf. Compute which original definitions
    /// are still reachable without enumerating the expanded instance tree.
    pub fn rtl_with_instance(
        &self,
        target: &str,
        comments: bool,
        binding: &CellInstance,
    ) -> Result<InstanceRtl> {
        let error = |msg| Error::new(self.root().design.at, "E_BIND", msg);
        if !matches!(target, "v" | "sv") {
            return Err(error("physical cells require v or sv"));
        }
        let mut parts = binding.logical.split('.');
        if parts.next() != Some(self.top.as_str()) {
            return Err(error("expected an absolute instance path"));
        }
        let mut original = BTreeSet::new();
        let mut chain = Vec::new();
        let mut key = &self.top;
        let mut path = self.top.clone();
        for name in parts {
            let calls = &self.definitions[key].design.instances;
            let index = calls
                .iter()
                .position(|call| call.name == name)
                .ok_or_else(|| error("unknown instance"))?;
            for call in calls.iter().filter(|call| call.name != name) {
                original.insert(&call.definition);
            }
            chain.push((key, index, path.clone()));
            key = &calls[index].definition;
            path.push('.');
            path.push_str(name);
        }
        if !self.definitions[key].design.instances.is_empty() {
            return Err(error("expected a leaf instance"));
        }
        for symbol in self.order.iter().rev() {
            if original.contains(symbol) {
                original.extend(
                    self.definitions[symbol]
                        .design
                        .instances
                        .iter()
                        .map(|c| &c.definition),
                );
            }
        }
        // A retained unparameterized leaf may have the very same name as
        // the external module. Rename its definition and all original calls.
        let mut retained = format!("xumi_logical_{}", binding.cell);
        while self.definitions.contains_key(&retained) {
            retained.push('$');
        }
        let ordinary = |key: &str| {
            let mut d = self.output_design(key);
            if d.instances.iter().any(|c| c.definition == binding.cell) {
                for call in &mut d.to_mut().instances {
                    if call.definition == binding.cell {
                        call.definition.clone_from(&retained);
                    }
                }
            }
            d
        };
        let mut text = String::new();
        for symbol in self.order.iter().filter(|s| original.contains(*s)) {
            if symbol != &binding.cell
                && !self.definitions[symbol]
                    .design
                    .instances
                    .iter()
                    .any(|c| c.definition == binding.cell)
            {
                self.with_rendered(symbol, target, comments, false, false, |chunk| {
                    text.push_str(&chunk.text)
                })?;
                continue;
            }
            let d = ordinary(symbol);
            let name = if symbol == &binding.cell {
                &retained
            } else {
                symbol
            };
            text.push_str(&emit_definition(
                &d,
                name,
                target,
                self.comment_path(&d, comments),
                false,
            )?);
        }
        // '$' cannot occur in source identifiers. Check generated symbols too.
        let mut aliases = BTreeSet::new();
        let mut physical = |symbol: &String| {
            if !original.contains(symbol) && symbol != &binding.cell {
                return symbol.clone();
            }
            let mut name = format!("xumi_bound_{symbol}");
            while self.definitions.contains_key(&name)
                || name == binding.cell
                || !aliases.insert(name.clone())
            {
                name.push('$');
            }
            name
        };
        let mut symbol = physical(key);
        let mut symbols = BTreeMap::from([(path, symbol.clone())]);
        let d = self.output_design(key);
        let mut offset = text.lines().count();
        let binding_line = append_cell(
            &mut text,
            &mut offset,
            &d,
            &symbol,
            self.comment_path(&d, comments),
            binding,
        );
        let mut bound_connections = serde_json::json!({});
        for (level, (parent, index, path)) in chain.into_iter().rev().enumerate() {
            let mut d = ordinary(parent);
            d.to_mut().instances[index].definition = symbol;
            symbol = physical(parent);
            symbols.insert(path, symbol.clone());
            let chunk = super::render(
                &d,
                &symbol,
                target,
                self.comment_path(&d, comments),
                false,
                level == 0,
            )?;
            text.push_str(&chunk.text);
            if level == 0 {
                // A different child symbol changes pin columns as well as lines.
                let mut locations = self.origins(parent);
                chunk.record(&d, &mut locations, target, offset);
                bound_connections = locations["instances"][&d.instances[index].name]["pins"].take();
            }
        }
        Ok(InstanceRtl {
            text,
            binding_line,
            symbols,
            bound_connections,
        })
    }
}
