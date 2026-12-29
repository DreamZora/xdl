//! Hardware and project inspection output. A logical object's identity is scoped by
//! the top-level parameters and never depends on node numbering or source lines.
mod project;

use crate::ir::{Bin, Design, Edge, Id, Op, ReadMode, ResetMode, Role, Signal, Type};
use crate::Span;
use num_bigint::BigUint;
use serde_json::{json, Map, Number, Value};
use sha2::{Digest, Sha256};

pub(crate) fn location(at: Span) -> Value {
    json!({"line": at.line, "column": at.column, "end_column": at.end_column})
}

pub(crate) fn integer(value: &BigUint) -> Value {
    // serde_json's arbitrary_precision keeps this numeric even beyond u128.
    Value::Number(
        value
            .to_string()
            .parse::<Number>()
            .expect("decimal BigUint"),
    )
}

fn label(ty: Type) -> String {
    match ty {
        Type::Bit => "bit".into(),
        Type::Clock => "clock".into(),
        Type::Reset => "reset".into(),
        Type::Uint(width) => format!("uint[{width}]"),
        Type::Sint(width) => format!("sint[{width}]"),
    }
}

fn binary(op: Bin) -> &'static str {
    match op {
        Bin::AddWrap => "+%",
        Bin::SubWrap => "-%",
        Bin::AddWide => "+&",
        Bin::UMul => "umul",
        Bin::SMul => "smul",
        Bin::And => "&",
        Bin::Or => "|",
        Bin::Xor => "^",
        Bin::Eq => "==",
        Bin::Ne => "!=",
        Bin::Lt => "<",
        Bin::Le => "<=",
        Bin::Gt => ">",
        Bin::Ge => ">=",
        Bin::Cat => "cat",
    }
}

fn node(id: Id, ty: Type, at: Span, op: &Op) -> Value {
    let mut entry = json!({
        "id": id, "type": label(ty), "width": ty.width(), "at": location(at)
    });
    let (name, args) = match op {
        Op::Ref(signal) => {
            entry["signal"] = json!(signal);
            ("ref", json!([]))
        }
        Op::Const(value) => {
            entry["value"] = integer(value);
            ("const", json!([]))
        }
        Op::Not(value) => ("!", json!([value])),
        Op::Mux(cond, yes, no) => ("mux", json!([cond, yes, no])),
        Op::Binary(op, a, b) => (binary(*op), json!([a, b])),
        Op::Slice { value, low } => {
            entry["low"] = json!(low);
            (
                if ty == Type::Bit { "bit_at" } else { "slice" },
                json!([value]),
            )
        }
    };
    entry["op"] = json!(name);
    entry["args"] = args;
    entry
}

pub(crate) fn hex(bytes: impl IntoIterator<Item = u8>) -> String {
    use std::fmt::Write;
    let mut result = String::with_capacity(64);
    for byte in bytes {
        write!(result, "{byte:02x}").unwrap();
    }
    result
}

// Storage roots are local node IDs in the IR. Sidecars use stable reference
// and source information instead. Neither format exposes the Vec index.
pub(crate) fn memories(d: &Design, at: &str, pin: impl Fn(Id) -> Value) -> Value {
    let mut result = Map::new();
    for m in &d.memories {
        let read = &m.read;
        let mode = match read.mode {
            ReadMode::Disjoint => "read_disjoint",
            ReadMode::Old => "read_old",
            ReadMode::New => "read_new",
            ReadMode::Now => "read_now",
        };
        let write = m.write.as_ref().map(|w| {
            json!({
                (at):location(w.at),
                "address":pin(w.address), "data":pin(w.data), "enable":pin(w.enable),
                "mask":w.mask.map(&pin)
            })
        });
        // Lowest address first. Pad the most significant byte of each word
        // with zero bits rather than hashing the spelling of a hex literal.
        let initial_sha256 = m.initial.as_ref().map(|words| {
            let mut hash = Sha256::new();
            for word in words.iter() {
                let mut bytes = word.to_bytes_le();
                bytes.resize(m.width.div_ceil(8), 0);
                hash.update(bytes);
            }
            hex(hash.finalize())
        });
        result.insert(
            m.name.clone(),
            json!({
                (at):location(m.at), "kind":if m.write.is_some() {"ram"} else {"rom"},
                "domain":m.domain, "width":m.width, "depth":m.depth,
                "width_at":location(m.width_at), "depth_at":location(m.depth_at),
                "address_width":d.nodes[read.address].ty.width(),
                "image":m.image, "init_at":m.init_at.map(location),
                "initial_sha256":initial_sha256,
                "read":{
                    (at):location(read.at), "mode":mode,
                    "latency":usize::from(read.mode != ReadMode::Now),
                    "result":read.name, "address":pin(read.address), "enable":read.enable.map(&pin)
                },
                "write":write
            }),
        );
        if read.mode == ReadMode::Disjoint {
            result[&m.name]["read"]["domain"] = json!(read.domain);
        }
    }
    Value::Object(result)
}

pub(crate) fn domains(design: &Design) -> Value {
    let mut result = Map::new();
    for (name, domain) in &design.domains {
        let mode = match domain.mode {
            ResetMode::Sync => "sync",
            ResetMode::Async => "async",
            ResetMode::AsyncSync => "async_sync",
        };
        let edge = match domain.edge {
            Edge::Rising => "rising",
            Edge::Falling => "falling",
            Edge::Both => "both",
        };
        let reset = domain.reset.as_ref().map(|signal| {
            json!({
                "signal": signal,
                "active_high": domain.active_high,
                "mode": mode,
                "priority": "before_update",
                "release_stages": if domain.mode == ResetMode::AsyncSync { 2 } else { 0 }
            })
        });
        result.insert(
            name.clone(),
            json!({
                "at": location(domain.at),
                "clock": domain.clock,
                "edge": edge,
                "reset": reset
            }),
        );
    }
    Value::Object(result)
}

#[cfg(feature = "interfaces")]
pub(crate) fn interface_pins(result: &mut Value, design: &Design) {
    for (pin, info) in &design.interface_pins {
        result["interface_pins"][pin] = json!({
            "path": info.path, "role": info.role, "kind": info.kind,
            "field_at": location(info.field_at), "type_at": location(info.type_at)
        });
    }
}

fn interface(design: &Design) -> Value {
    let parameters: Map<_, _> = design
        .parameters
        .iter()
        .map(|(name, value)| (name.clone(), integer(value)))
        .collect();
    let latch = design.latch.as_ref().map(|control| {
        json!({
            "gate": control.gate, "high": control.high, "at": location(control.at)
        })
    });
    let result = json!({
        "source": design.source, "module": design.module,
        "parameters": parameters, "domains": domains(design), "latch": latch
    });
    #[cfg(feature = "interfaces")]
    let result = {
        let mut result = result;
        interface_pins(&mut result, design);
        result
    };
    result
}

fn signal_type(s: &Signal) -> Value {
    json!({
        "at": location(s.at), "type": label(s.ty), "width": s.ty.width(), "domain": s.domain
    })
}

// Signed graphs must not be interpreted as unsigned v1 IR.
fn signed_words(design: &Design) -> bool {
    #[cfg(feature = "named-data")]
    fn signed_layout(layout: &crate::ir::SharedLayout) -> bool {
        match &layout.body {
            crate::ir::LayoutBody::Parameter(actual) => signed_layout(actual),
            crate::ir::LayoutBody::Word(ty) => matches!(ty, Type::Sint(_)),
            crate::ir::LayoutBody::Array {
                element, nested, ..
            } => matches!(element, Type::Sint(_)) || nested.as_ref().is_some_and(signed_layout),
            crate::ir::LayoutBody::Enum(_) => false,
            crate::ir::LayoutBody::Struct(fields) => fields.iter().any(|f| {
                matches!(f.ty, Type::Sint(_)) || f.nested.as_ref().is_some_and(signed_layout)
            }),
        }
    }
    #[cfg(feature = "named-data")]
    if design.layouts.values().any(signed_layout) {
        return true;
    }
    design.signals.iter().any(|s| matches!(s.ty, Type::Sint(_)))
        || design.nodes.iter().any(|n| matches!(n.ty, Type::Sint(_)))
}

pub fn dump(design: &Design) -> Value {
    let mut nodes: Vec<_> = design
        .nodes
        .iter()
        .enumerate()
        .map(|(id, n)| node(id, n.ty, n.at, &n.op))
        .collect();
    let mut signals = Map::new();
    let mut levels = Map::new();
    for s in &design.signals {
        let direction = match s.role {
            Role::Input => Some("input"),
            Role::Output { .. } => Some("output"),
            _ => None,
        };
        let port_role = direction.map(|_| match s.ty {
            Type::Clock => "clock",
            Type::Reset => "reset",
            // Single-domain shorthand accepts a bit input as the reset.
            Type::Bit
                if design
                    .domains
                    .values()
                    .any(|d| d.reset.as_ref() == Some(&s.name)) =>
            {
                "reset"
            }
            _ => "data",
        });
        let mut record = signal_type(s);
        #[cfg(feature = "named-data")]
        if let Some(layout) = design.layouts.get(&s.name) {
            record["layout"] = data_layout(layout);
        }
        record["object_id"] = json!(format!("{}.{}", design.module, s.name));
        record["bits"] = json!({"low": 0, "high": s.ty.width() - 1});
        record["direction"] = json!(direction);
        record["port_role"] = json!(port_role);
        match &s.role {
            Role::Input => record["role"] = json!("input"),
            Role::Released => record["role"] = json!("released"),
            Role::Memory { index } => {
                record["role"] = json!("read_port");
                record["memory"] = json!(design.memories[*index].name);
            }
            Role::InstanceOutput => record["role"] = json!("instance_output"),
            Role::Output { drive } => {
                record["role"] = json!("output");
                let assignment = if design.latch.is_some() {
                    "follow"
                } else {
                    "drive"
                };
                record[assignment] = json!(drive);
            }
            Role::Let { bind } => {
                record["role"] = json!("wire");
                record["bind"] = json!(bind);
            }
            Role::Reg { reset, next } => {
                record["role"] = json!("register");
                if let Some(value) = reset {
                    record["reset_value"] = json!(value);
                }
                record["next"] = json!(next);
            }
            Role::SyncLevel { source, source_at } => {
                // v1 exposes both flops. Append their roots without renumbering
                // any nodes referenced by the original checked graph.
                let meta = format!("xdl${}$meta", s.name);
                levels.insert(
                    s.name.clone(),
                    json!({
                        "source": source, "stages": [meta, s.name], "at": location(*source_at)
                    }),
                );
                record["role"] = json!("register");
                let mut first = record.clone();
                first["object_id"] = json!(format!("{}.{}", design.module, meta));
                let domain = &design.domains[s.domain.as_ref().expect("sync_level has a domain")];
                for (stage, value, at) in
                    [(&mut first, source, *source_at), (&mut record, &meta, s.at)]
                {
                    if domain.reset.is_some() {
                        stage["reset_value"] = json!(nodes.len());
                        nodes.push(node(nodes.len(), s.ty, s.at, &Op::Const(0u8.into())));
                    }
                    stage["next"] = json!(nodes.len());
                    nodes.push(node(nodes.len(), s.ty, at, &Op::Ref(value.clone())));
                }
                signals.insert(meta, first);
            }
        }
        signals.insert(s.name.clone(), record);
    }
    let mut result = interface(design);
    result["format"] = json!(if signed_words(design) {
        "xdl-ir-v2"
    } else {
        "xdl-ir-v1"
    });
    result["at"] = location(design.at);
    result["variant"] = json!("next");
    if !design.instances.is_empty() {
        result["instances"] = project::instances(design);
    }
    if !design.memories.is_empty() {
        result["memories"] = memories(design, "at", Value::from);
    }
    result["signals"] = Value::Object(signals);
    result["nodes"] = Value::Array(nodes);
    result["sync_level"] = Value::Object(levels);
    result
}
#[cfg(feature = "named-data")]
/// Describe the logical identity of a packed value without source locations.
pub fn data_layout(layout: &crate::ir::Layout) -> Value {
    use crate::ir::LayoutBody;
    let mut value = json!({"name":layout.name,"width":layout.width});
    match &layout.body {
        LayoutBody::Array {
            shape,
            element,
            nested,
        } => {
            value["shape"] = json!(shape);
            value["element"] = json!(label(*element));
            if let Some(inner) = nested {
                value["element_layout"] = data_layout(inner);
            }
        }
        LayoutBody::Parameter(actual) => return data_layout(actual),
        LayoutBody::Word(ty) => value["type"] = json!(label(*ty)),
        LayoutBody::Enum(fields) => value["variants"] = json!(fields),
        LayoutBody::Struct(fields) => {
            value["fields"]=Value::Array(fields.iter().map(|field|{
                let mut f=json!({"name":field.name,"low":field.low,"width":field.ty.width(),"type":label(field.ty)});
                if let Some(inner)=&field.nested {f["layout"]=data_layout(inner);}
                f
            }).collect());
        }
    }
    value
}
