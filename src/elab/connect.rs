//! Lower a structural connection only after both endpoint specializations are
//! known. The result is the same set of call arguments and drives as hand
//! wiring, including the distinct source span of each end of a connection.
use super::*;
use crate::syntax::{ExprKind, InterfaceEnd};

type Fields<'a> = BTreeMap<&'a str, (&'a crate::ir::InterfacePin, &'a Signal)>;
type Groups<'a> = BTreeMap<&'a str, Fields<'a>>;

fn groups(d: &Design) -> Groups<'_> {
    let mut result = Groups::new();
    for signal in &d.signals {
        if let Some(pin) = d.interface_pins.get(&signal.name) {
            let (endpoint, field) = pin.path.split_once('.').expect("interface field");
            result
                .entry(endpoint)
                .or_default()
                .insert(field, (pin, signal));
        }
    }
    result
}

struct Site<'a> {
    block: usize,
    binding: usize,
    owner: Option<&'a str>,
}

struct End<'a> {
    port: &'a Name,
    instance: Option<String>,
    fields: &'a Fields<'a>,
    #[cfg(feature = "named-data")]
    design: &'a Design,
}

impl End<'_> {
    fn wire(&self, pin: &str) -> String {
        match &self.instance {
            Some(name) => format!("{name}.{pin}"),
            None => pin.to_owned(),
        }
    }
}

impl Builder {
    fn link_end<'a>(
        &'a self,
        endpoint: &'a InterfaceEnd,
        upstream: bool,
        owner: Option<&str>,
        calls: &BTreeMap<&str, Site<'_>>,
        children: &BTreeMap<String, (&str, &'a Design)>,
        tables: &'a BTreeMap<&str, Groups<'a>>,
    ) -> Result<End<'a>> {
        let port = &endpoint.port;
        let (instance, symbol) = if let Some(site) = &endpoint.instance {
            #[cfg(feature = "static-generate")]
            let name = if endpoint.indices.is_empty() {
                site.text.clone()
            } else {
                self.indexed_name(&site.text, &endpoint.indices)?
            };
            #[cfg(not(feature = "static-generate"))]
            let name = site.text.clone();
            let &(symbol, _) = children.get(&name).ok_or_else(|| {
                Error::new(site.at, "E_NAME", format!("unknown child instance {name}"))
            })?;
            (Some(name), symbol)
        } else {
            (None, "")
        };
        let fields = tables[symbol].get(port.text.as_str()).ok_or_else(|| {
            Error::new(
                port.at,
                "E_INTERFACE",
                format!("expected a declared interface, got {}", port.text),
            )
        })?;
        // A parent's sink is an input inside the module, while a child
        // provides the forward fields on its source endpoint.
        let role = if upstream == instance.is_some() {
            "source"
        } else {
            "sink"
        };
        // All fields in a group share a domain. A combinational or
        // single-clock child inherits its site; a multiclock child's
        // formal domain is translated by the actual clock/reset bindings.
        let (pin, field) = fields.first_key_value().expect("nonempty interface").1;
        let domain = match instance.as_deref() {
            None => field.domain.as_deref(),
            Some(name) => match self.multi.get(name) {
                Some(binding) => field.domain.as_ref().map(|d| binding.domains[d].as_str()),
                None => calls[name].owner,
            },
        };
        if domain != owner {
            let name = match &instance {
                Some(site) => format!("{site}.{}", port.text),
                None => port.text.clone(),
            };
            return Err(Error::new(
                port.at,
                "E_CDC",
                format!(
                    "{name} belongs to {}, accessed from {}",
                    domain.unwrap_or("outside sync"),
                    owner.unwrap_or("outside sync")
                ),
            ));
        }
        if pin.role != role {
            return Err(Error::new(
                port.at,
                "E_INTERFACE",
                format!("expected {role} {}, got {}", port.text, pin.role),
            ));
        }
        Ok(End {
            port,
            #[cfg(feature = "named-data")]
            design: instance
                .as_ref()
                .map_or(&self.design, |site| children[site].1),
            instance,
            fields,
        })
    }

    pub(crate) fn connect(
        &self,
        module: &Module,
        children: &BTreeMap<String, (&str, &Design)>,
    ) -> Result<Option<Box<Module>>> {
        if !module
            .blocks
            .iter()
            .flat_map(|b| &b.bindings)
            .any(|b| matches!(b, Binding::Connect(_)))
        {
            return Ok(None);
        }
        // Index once per definition, not once per call or per connection.
        let mut tables = BTreeMap::from([("", groups(&self.design))]);
        for &(symbol, child) in children.values() {
            tables.entry(symbol).or_insert_with(|| groups(child));
        }
        let mut lowered = Box::new(module.clone());
        let mut pins = 65_536usize;
        let mut bytes = 1usize << 24;
        // A reverse field may belong to a call in an earlier or later
        // block. Keep the original binding indices until every link is wired.
        let mut calls = BTreeMap::new();
        for (i, block) in module.blocks.iter().enumerate() {
            for (j, binding) in block.bindings.iter().enumerate() {
                if let Binding::Instance(call) = binding {
                    calls.insert(
                        call.name.text.as_str(),
                        Site {
                            block: i,
                            binding: j,
                            owner: block.domain.as_ref().map(|d| d.text.as_str()),
                        },
                    );
                }
            }
        }
        for (i, block) in module.blocks.iter().enumerate() {
            let owner = block.domain.as_ref().map(|d| d.text.as_str());
            for binding in &block.bindings {
                let Binding::Connect(link) = binding else {
                    continue;
                };
                if module.latch.is_some() {
                    return Err(Error::new(
                        link.0.port.at,
                        "E_INTERFACE",
                        "use follow for latch outputs",
                    ));
                }
                let a = self.link_end(&link.0, true, owner, &calls, children, &tables)?;
                let b = self.link_end(&link.1, false, owner, &calls, children, &tables)?;
                let limit = || {
                    Error::new(
                        a.port.at,
                        "E_LIMIT",
                        "connect expansion exceeds 65536 fields or 16 MiB of names",
                    )
                };
                pins = pins.checked_sub(a.fields.len()).ok_or_else(limit)?;
                for (end, peer) in [(&a, &b), (&b, &a)] {
                    if let Some(extra) = end.fields.keys().find(|k| !peer.fields.contains_key(**k))
                    {
                        return Err(Error::new(
                            peer.port.at,
                            "E_INTERFACE",
                            format!(
                                "missing {}.{extra} required by {}",
                                peer.port.text, end.port.text
                            ),
                        ));
                    }
                }
                for (field, &(left, lhs)) in a.fields {
                    let (right, rhs) = b.fields[field];
                    let forward = matches!(lhs.role, Role::Input) != a.instance.is_some();
                    if forward == (matches!(rhs.role, Role::Input) != b.instance.is_some()) {
                        return Err(Error::new(
                            b.port.at,
                            "E_INTERFACE",
                            format!(
                                "incompatible direction for {} and {}",
                                left.path, right.path
                            ),
                        ));
                    }
                    if lhs.ty != rhs.ty {
                        return Err(Error::new(
                            b.port.at,
                            "E_TYPE",
                            format!(
                                "connect {} ({:?}) to {} ({:?}) requires identical types",
                                left.path, lhs.ty, right.path, rhs.ty
                            ),
                        ));
                    }
                    // Named data has a uint carrier. Equal physical types do
                    // not imply equal shapes, enum codes or nested fields.
                    #[cfg(feature = "named-data")]
                    {
                        let l = self.port_layout(a.instance.as_deref(), a.design, &lhs.name);
                        let r = self.port_layout(b.instance.as_deref(), b.design, &rhs.name);
                        if l != r {
                            let detail = match (l, r) {
                                (Some(x), Some(y)) => super::data::layout_detail(x, y),
                                _ => String::new(),
                            };
                            return Err(Error::new(
                                b.port.at,
                                "E_TYPE",
                                format!(
                                    "connect {} ({}) to {} ({}) requires identical layouts{}",
                                    a.wire(&left.path),
                                    l.map_or("raw", |x| &x.name),
                                    b.wire(&right.path),
                                    r.map_or("raw", |x| &x.name),
                                    detail
                                ),
                            )
                            .related(&b.design.source, right.field_at));
                        }
                    }
                    let (src, source, dst, target) = if forward {
                        (&a, left, &b, right)
                    } else {
                        (&b, right, &a, left)
                    };
                    let length = source.path.len()
                        + target.path.len()
                        + src.instance.as_ref().map_or(0, |s| s.len() + 1);
                    bytes = bytes.checked_sub(length).ok_or_else(limit)?;
                    let value = Expr {
                        at: src.port.at,
                        kind: ExprKind::Ref(src.wire(&source.path)),
                    };
                    let receiver = Name {
                        at: dst.port.at,
                        text: target.path.clone(),
                    };
                    if let Some(site) = &dst.instance {
                        let pos = &calls[site.as_str()];
                        let Binding::Instance(call) =
                            &mut lowered.blocks[pos.block].bindings[pos.binding]
                        else {
                            unreachable!()
                        };
                        call.inputs.push((receiver, value));
                    } else {
                        lowered.blocks[i].drives.push((receiver, value));
                    }
                }
            }
        }
        for output in &mut lowered.blocks {
            output
                .bindings
                .retain(|b| !matches!(b, Binding::Connect(_)));
        }
        Ok(Some(lowered))
    }
}
