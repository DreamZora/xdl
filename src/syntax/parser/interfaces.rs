//! Local data-only interface declarations. Expand in header order, preserving
//! the path for source resolution and the field declaration for diagnostics.
use super::{Error, Name, Parser, Port, Result, Timing, Type};
use crate::ir::InterfacePin;
use crate::syntax::InterfaceEnd;
use std::collections::{BTreeMap, BTreeSet};

pub(super) enum Entry {
    Plain(Port),
    Group {
        endpoint: Name,
        kind: Name,
        domain: Option<Name>,
        sink: bool,
    },
}

pub(super) struct Expansion {
    pub(super) ports: Vec<Port>,
    pub(super) pins: BTreeMap<String, InterfacePin>,
    pub(super) unused: Vec<Type>,
}

struct Definition {
    used: bool,
    name: Name,
    fields: Vec<Port>,
    bytes: usize,
}

impl Parser<'_> {
    pub(super) fn interface_end(&mut self) -> Result<InterfaceEnd> {
        let base = self.name()?;
        #[cfg(feature = "static-generate")]
        let indices = self.indices(0)?.0;
        let (instance, port) = if self.eat(".") {
            (Some(base), self.name()?)
        } else {
            #[cfg(feature = "static-generate")]
            if !indices.is_empty() {
                return Err(
                    self.expected("E_INTERFACE", "a child interface after the instance index")
                );
            }
            (None, base)
        };
        Ok(InterfaceEnd {
            instance,
            #[cfg(feature = "static-generate")]
            indices,
            port,
        })
    }

    pub(super) fn field_name(&mut self, mut name: Name, allowed: bool) -> Result<Name> {
        if allowed && self.eat(".") {
            name.append_segment(&self.name()?);
        }
        Ok(name)
    }

    pub(super) fn port_list(&mut self, timing: &mut Vec<Timing>) -> Result<Vec<Entry>> {
        let mut entries = Vec::new();
        loop {
            let entry = if matches!(self.here().text, "sink" | "source") {
                let sink = self.take().text == "sink";
                let endpoint = self.binding_name(true)?;
                self.need(":")?;
                let kind = self.name()?;
                let domain = self.annotations(&endpoint, &Type::Bit, timing)?;
                if domain.as_ref().is_some_and(|d| d.text == "async") {
                    return Err(Error::new(
                        endpoint.at,
                        "E_DOMAIN",
                        "interface ports require a synchronous domain",
                    ));
                }
                Entry::Group {
                    endpoint,
                    kind,
                    domain,
                    sink,
                }
            } else {
                Entry::Plain(self.port(timing)?)
            };
            entries.push(entry);
            if !self.eat(",") {
                return Ok(entries);
            }
        }
    }

    fn interface_definition(&mut self) -> Result<Definition> {
        let name = self.name()?;
        self.need("{")?;
        let start = self.tokens;
        let mut fields = Vec::new();
        let mut seen = BTreeSet::new();
        loop {
            let input = self.eat("in");
            if !input && !self.eat("out") {
                return Err(self.expected("E_INTERFACE", "an in or out data field"));
            }
            let field = self.binding_name(true)?;
            if !seen.insert(field.text.clone()) {
                return Err(Error::new(
                    field.at,
                    "E_DUP",
                    format!("duplicate field {}.{}", name.text, field.text),
                ));
            }
            self.need(":")?;
            if !matches!(self.here().text, "bit" | "uint" | "sint") {
                return Err(self.expected("E_INTERFACE", "bit, uint[width] or sint[width]"));
            }
            let location = self.here().at;
            let ty = self.ty(false)?;
            if !matches!(ty, Type::Bit | Type::Uint(_) | Type::Sint(_)) {
                return Err(Error::new(
                    location,
                    "E_INTERFACE",
                    "expected bit, uint[width] or sint[width]; unpack named fields explicitly",
                ));
            }
            fields.push(Port {
                name: field,
                input,
                ty,
                domain: None,
            });
            if !self.eat(",") {
                break;
            }
        }
        self.need("}")?;
        let bytes = start[..start.len() - self.tokens.len()]
            .iter()
            .map(|t| t.text.len())
            .sum();
        Ok(Definition {
            used: false,
            name,
            fields,
            bytes,
        })
    }

    pub(super) fn expand_interfaces(&mut self, entries: Vec<Entry>) -> Result<Expansion> {
        let mut types = BTreeMap::new();
        while self.eat("interface") {
            let def = self.interface_definition()?;
            if types.contains_key(&def.name.text) {
                return Err(Error::new(
                    def.name.at,
                    "E_DUP",
                    format!("duplicate interface {}", def.name.text),
                ));
            }
            types.insert(def.name.text.clone(), def);
        }
        for function in &self.const_functions {
            if let Some(interface) = types.get(&function.name.text) {
                return Err(Error::new(
                    interface.name.at,
                    "E_DUP",
                    format!("interface {} conflicts with const fn", function.name.text),
                ));
            }
        }
        let mut ports = Vec::new();
        let mut pins = BTreeMap::new();
        let mut endpoints = BTreeSet::new();
        // Bound the Cartesian expansion, including long identifiers and
        // repeated width expressions, before allocating any cloned fields.
        let mut pin_budget = 65_536usize;
        let mut text_budget = 1usize << 20;
        for entry in entries {
            let (endpoint, kind, domain, sink) = match entry {
                Entry::Plain(port) => {
                    ports.push(port);
                    continue;
                }
                Entry::Group {
                    endpoint,
                    kind,
                    domain,
                    sink,
                } => (endpoint, kind, domain, sink),
            };
            if !endpoints.insert(endpoint.text.clone()) {
                return Err(Error::new(
                    endpoint.at,
                    "E_DUP",
                    format!("duplicate interface port {}", endpoint.text),
                ));
            }
            let def = types.get_mut(&kind.text).ok_or_else(|| {
                Error::new(
                    kind.at,
                    "E_INTERFACE",
                    format!("unknown interface {}", kind.text),
                )
            })?;
            def.used = true;
            let prefix =
                endpoint.text.len() + kind.text.len() + domain.as_ref().map_or(0, |d| d.text.len());
            let cost = def
                .bytes
                .saturating_add(prefix.saturating_mul(def.fields.len()));
            if def.fields.len() > pin_budget || cost > text_budget {
                return Err(Error::new(
                    endpoint.at,
                    "E_LIMIT",
                    "interface expansion exceeds 65536 pins or 1048576 token bytes",
                ));
            }
            pin_budget -= def.fields.len();
            text_budget -= cost;
            for field in &def.fields {
                let flat = format!("{}_{}", endpoint.text, field.name.text);
                let info = InterfacePin {
                    path: format!("{}.{}", endpoint.text, field.name.text),
                    role: if sink { "sink" } else { "source" },
                    kind: kind.text.clone(),
                    field_at: field.name.at,
                    type_at: def.name.at,
                };
                if let Some(old) = pins.insert(flat.clone(), info) {
                    return Err(Error::new(
                        endpoint.at,
                        "E_DUP",
                        format!(
                            "{} collides with {}.{} as {flat}",
                            old.path, endpoint.text, field.name.text
                        ),
                    ));
                }
                ports.push(Port {
                    name: Name {
                        text: flat,
                        at: endpoint.at,
                    },
                    input: field.input ^ sink,
                    ty: field.ty.clone(),
                    domain: domain.clone(),
                });
            }
        }
        // Even an unconnected declaration must have valid field widths.
        let unused = types
            .into_values()
            .filter(|def| !def.used)
            .flat_map(|def| def.fields.into_iter().map(|p| p.ty))
            .collect();
        Ok(Expansion {
            ports,
            pins,
            unused,
        })
    }
}
