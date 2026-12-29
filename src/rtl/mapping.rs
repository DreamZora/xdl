//! Sidecar for the two RTL renderings. Offsets come from the emitter, never
//! from parsing generated comments. All graph indices stay local to this pass.
use super::render;
use crate::dump::{domains, hex, integer, memories};
use crate::ir::{Design, Id, Op, ResetMode, Role, Signal, Type};
use crate::project::Build;
use crate::syntax::Binding;
use crate::{Error, Result, Span};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;

pub(super) enum Site {
    Module,
    Memory(String),
    MemoryPin(String, &'static str),
    Signal(String),
    Driver(String, Id),
    Instance(String),
    Pin(String, String),
    Generated(Span, usize, &'static str),
}

// Preserve repeated operands and their order. The source operator span and
// reference list describe a driver even when Verilog substitutes a width wire.
fn references(d: &Design, root: Id) -> Vec<&str> {
    let mut result = Vec::new();
    let mut stack = vec![root];
    while let Some(id) = stack.pop() {
        let op = &d.nodes[id].op;
        if let Op::Ref(signal) = op {
            result.push(signal.as_str());
        } else {
            let start = stack.len();
            stack.extend(op.operands());
            stack[start..].reverse();
        }
    }
    result
}

fn signal(d: &Design, s: &Signal) -> Value {
    let role = match s.role {
        Role::Input => "input",
        Role::Released => "released",
        Role::Output { .. } => "output",
        Role::Reg { .. } => "reg",
        Role::Let { .. } => "let",
        Role::Memory { .. } => "read_port",
        Role::InstanceOutput => "instance_output",
        Role::SyncLevel { .. } => "sync_level",
    };
    let usage = match s.ty {
        Type::Clock => "clock",
        Type::Reset => "reset",
        _ if d
            .domains
            .values()
            .any(|v| v.reset.as_ref() == Some(&s.name)) =>
        {
            "reset"
        }
        _ => "data",
    };
    let mut item = json!({
        "source":s.at, "role":role, "usage":usage, "domain":s.domain,
        "lsb":0, "msb":s.ty.width()-1
    });
    if matches!(s.role, Role::Input) && s.name.contains('$') {
        item["generated"] = json!("synchronized_reset");
    }
    if let Role::Memory { index } = s.role {
        item["memory"] = json!(d.memories[index].name);
    }
    if let Role::SyncLevel { source, source_at } = &s.role {
        item["synchronizer"] = json!({
            "source":*source_at, "input":source,
            "stages":[format!("xdl${}$meta",s.name),s.name]
        });
    }
    item
}

type Targets = BTreeMap<&'static str, crate::rtlil::Tables>;
type Tables = BTreeMap<String, Targets>;

enum Trace<'a> {
    Json,
    Compact(&'a mut Tables),
    Verify(&'a mut Value),
}

impl Trace<'_> {
    fn rows(&mut self, symbol: &str, target: &'static str) -> crate::rtlil::Rows<'_> {
        use crate::rtlil::Rows;
        match self {
            Self::Json => Rows::Json(None),
            Self::Compact(all) => Rows::Compact(
                all.entry(symbol.to_owned())
                    .or_default()
                    .entry(target)
                    .or_default(),
            ),
            // Only a complete match may compare equal to the null left by take.
            // An absent target stays absent. A saved null is not a valid table.
            Self::Verify(saved) => Rows::Json(Some(
                saved
                    .get_mut("definitions")
                    .and_then(|defs| defs.get_mut(symbol))
                    .and_then(|def| def.get_mut("netlists"))
                    .and_then(|nets| nets.get_mut(target))
                    .map(Value::take)
                    .unwrap_or(Value::Null),
            )),
        }
    }
}

#[derive(serde::Serialize)]
#[serde(untagged)]
enum Part<'a, T> {
    Meta(&'a Value),
    Section(T),
}

type Section<'a, T> = BTreeMap<&'a str, Part<'a, T>>;
type Definitions<'a> = BTreeMap<&'a str, Section<'a, &'a Targets>>;

// Serialize all ordinary fields by reference and substitute a typed
// section at its original sorted position, without cloning the JSON tree.
fn section<'a, T>(object: &'a Map<String, Value>, key: &'static str, part: T) -> Section<'a, T> {
    let mut fields: BTreeMap<_, _> = object
        .iter()
        .map(|(k, v)| (k.as_str(), Part::Meta(v)))
        .collect();
    fields.insert(key, Part::Section(part));
    fields
}

impl Build {
    pub(super) fn origins(&self, symbol: &str) -> Value {
        let mut physical = self.output_design(symbol);
        // Domain metadata describes the reset arriving at the flops. RAM
        // additionally samples the public assertion pin on its write edge.
        if self.top != symbol {
            for key in &self.definitions[symbol].release_domains {
                let domain = physical.to_mut().domains.get_mut(key).unwrap();
                domain.reset = Some(super::clocks::local_reset(key));
                domain.mode = ResetMode::Async;
                domain.active_high = true;
            }
        }
        let d = &*physical;
        let parameters: Map<_, _> = d
            .parameters
            .iter()
            .map(|(k, v)| (k.clone(), integer(v)))
            .collect();
        let signals: Map<_, _> = d
            .signals
            .iter()
            .map(|s| (s.name.clone(), signal(d, s)))
            .collect();
        let calls: BTreeMap<_, _> = self
            .module(symbol)
            .blocks
            .iter()
            .flat_map(|b| &b.bindings)
            .filter_map(|binding| match binding {
                Binding::Instance(call) => Some((call.name.text.as_str(), call)),
                _ => None,
            })
            .collect();
        let mut instances = Map::new();
        for call in &d.instances {
            let mut pins = Map::new();
            for (port, expr) in &calls[call.name.as_str()].inputs {
                #[cfg(feature = "interfaces")]
                let name = &port.text.replace('.', "_");
                #[cfg(not(feature = "interfaces"))]
                let name = &port.text;
                let refs = match call.controls.get(name) {
                    Some(pin) => vec![pin.as_str()],
                    None => references(d, call.inputs[name]),
                };
                pins.insert(
                    name.clone(),
                    json!({
                        "source":port.at,"actual":expr.at,
                        "direction":"input", "references":refs
                    }),
                );
            }
            for (port, wire) in &call.controls {
                if !pins.contains_key(port) {
                    pins.insert(
                        port.clone(),
                        json!({
                            "source":call.at,"direction":"input","references":[wire],
                            "generated":"synchronized_reset"
                        }),
                    );
                }
            }
            for (port, wire) in &call.outputs {
                // XDL binds every return port implicitly at the call site.
                pins.insert(
                    port.clone(),
                    json!({
                        "source":call.at,"direction":"output","wire":wire
                    }),
                );
            }
            let mut instance = json!({"source":call.at,"definition":call.definition});
            instance["pins"] = Value::Object(pins);
            instances.insert(call.name.clone(), instance);
        }
        let mut def = json!({
            "module":d.module, "source":d.source, "at":d.at,
            "generated":{}
        });
        // Move assembled subtrees into place. json! would serialize each
        // nested Value again, including every pin and source coordinate.
        def["parameters"] = Value::Object(parameters);
        def["signals"] = Value::Object(signals);
        def["instances"] = Value::Object(instances);
        #[cfg(feature = "interfaces")]
        crate::dump::interface_pins(&mut def, d);
        if !d.memories.is_empty()
            || d.domains.len() > 1
            || d.signals.iter().any(|s| {
                matches!(s.role, Role::Released)
                    || matches!(s.role, Role::Input) && s.name.contains('$')
            })
        {
            def["domains"] = domains(d);
        }
        if !d.memories.is_empty() {
            def["memories"] = memories(
                d,
                "source",
                |id| json!({"source":d.nodes[id].at, "references":references(d,id)}),
            );
            for memory in &d.memories {
                let domain = &self.definitions[symbol].design.domains[&memory.domain];
                if memory.write.is_some() && domain.mode == ResetMode::AsyncSync {
                    def["memories"][&memory.name]["write"]["async_assertion"] = json!({
                        "signal": domain.reset, "active_high": domain.active_high
                    });
                }
            }
        }
        def
    }

    // The instance edges in definitions are the authoritative, lossless
    // hierarchy. Supply a convenience index only when it fits in full.
    fn paths(&self) -> Option<BTreeMap<String, &str>> {
        let mut paths = BTreeMap::from([(self.top.clone(), self.top.as_str())]);
        let mut pending = vec![(&self.top, self.top.clone())];
        let mut bytes = 0usize;
        while let Some((symbol, path)) = pending.pop() {
            for call in &self.definitions[symbol].design.instances {
                bytes = bytes.saturating_add(path.len() + 1 + call.name.len());
                if paths.len() > 65536 || bytes > 16 << 20 {
                    return None;
                }
                let child = format!("{path}.{}", call.name);
                paths.insert(child.clone(), call.definition.as_str());
                pending.push((&call.definition, child));
            }
        }
        Some(paths)
    }

    /// Generate one deterministic sidecar for both complete files, including
    /// the exact source snapshot and the default constraint scenario.
    pub fn rtl_map(&self, comments: bool, simulation: bool) -> Result<Value> {
        let mut definitions: Map<_, _> = self
            .order
            .iter()
            .map(|key| (key.clone(), self.origins(key)))
            .collect();
        let mut outputs = Map::new();
        for target in ["sv", "v"] {
            let mut hash = Sha256::new();
            let mut lines = 0;
            for symbol in &self.order {
                let d = &*self.output_design(symbol);
                let rtl = render(
                    d,
                    symbol,
                    target,
                    self.comment_path(d, comments),
                    simulation,
                    true,
                )
                .map_err(|mut e| {
                    e.source = Some(d.source.clone());
                    e
                })?;
                hash.update(rtl.text.as_bytes());
                lines += rtl.record(d, &mut definitions[symbol], target, lines);
            }
            outputs.insert(
                target.into(),
                json!({"lines":lines,"sha256":hex(hash.finalize())}),
            );
        }
        let sources: BTreeMap<_, _> = self
            .source_files()
            .map(|(path, text)| (path, hex(Sha256::digest(text))))
            .collect();
        let timing_files: Vec<_> = self
            .external
            .iter()
            .map(|(path, text)| json!({"file":path,"sha256":hex(Sha256::digest(text))}))
            .collect();
        let mut map = json!({
            "format":"xdl-rtl-map-v1","top":self.top,
            "options":{"source_comments":comments,"sim_rtl":simulation},
            "sources":sources, "paths":self.paths()
        });
        map["timing_files"] = Value::Array(timing_files);
        map["timing"] = self.timing_json();
        map["outputs"] = Value::Object(outputs);
        map["definitions"] = Value::Object(definitions);
        // Include the exact text of each reachable input by digest, even when
        // a comment-only edit leaves the normalized word stream unchanged.
        let mut images = BTreeMap::new();
        for def in self.definitions.values() {
            for name in def.design.memories.iter().filter_map(|m| m.image.as_ref()) {
                images
                    .entry(name)
                    .or_insert_with(|| hex(Sha256::digest(&self.images()[name])));
            }
        }
        if !images.is_empty() {
            map["images"] = json!(images);
        }
        Ok(map)
    }

    /// Extend the original two-dialect map only when requested. Direct
    /// netlists have no behavioral dual-edge mode.
    pub fn netmap(&self, comments: bool) -> Result<Value> {
        self.netmap_inner(comments, Trace::Json)
    }

    /// Render in memory before the CLI opens its destination. Trace rows
    /// are sorted once and serialized directly, never expanded to Value.
    pub fn netmap_text(&self, comments: bool) -> Result<String> {
        let mut output =
            self.encode_netmap(comments, |fields| serde_json::to_string_pretty(fields))?;
        output.push('\n');
        Ok(output)
    }

    /// Encode directly into a JSON response without allocating a Value per
    /// gate and wire. The result is one JSON object, without a line break.
    pub fn netmap_json(&self, comments: bool) -> Result<Box<serde_json::value::RawValue>> {
        self.encode_netmap(comments, |fields| serde_json::value::to_raw_value(fields))
    }

    fn encode_netmap<T>(
        &self,
        comments: bool,
        encode: impl FnOnce(&Section<'_, Definitions<'_>>) -> serde_json::Result<T>,
    ) -> Result<T> {
        let mut tables = Tables::new();
        let map = self.netmap_inner(comments, Trace::Compact(&mut tables))?;
        let invalid = || {
            Error::new(
                self.root().design.at,
                "E_TARGET",
                "incomplete generated netmap",
            )
        };
        let fields = map.as_object().ok_or_else(invalid)?;
        let metadata = fields
            .get("definitions")
            .and_then(Value::as_object)
            .filter(|defs| defs.len() == tables.len())
            .ok_or_else(invalid)?;
        let mut definitions = BTreeMap::new();
        for (name, def) in metadata {
            let rows = tables
                .get(name)
                .filter(|rows| rows.contains_key("rtlil") && rows.contains_key("gates"))
                .ok_or_else(invalid)?;
            definitions.insert(
                name.as_str(),
                section(def.as_object().ok_or_else(invalid)?, "netlists", rows),
            );
        }
        encode(&section(fields, "definitions", definitions))
            .map_err(|err| Error::new(self.root().design.at, "E_TARGET", err.to_string()))
    }

    // Consume only the private copy produced by the strict decoder.
    pub(crate) fn verify_owned_netmap(&self, mut saved: Value, comments: bool) -> Result<()> {
        let current = self.netmap_inner(comments, Trace::Verify(&mut saved))?;
        self.compare_map(&saved, current)
    }

    fn netmap_inner(&self, comments: bool, mut trace: Trace<'_>) -> Result<Value> {
        let mut map = self.rtl_map(comments, false)?;
        map["format"] = json!("xdl-netmap-v1");
        for target in ["rtlil", "gates"] {
            let mut hash = Sha256::new();
            let mut lines = 0;
            for symbol in &self.order {
                let d = &*self.output_design(symbol);
                let text = crate::rtlil::render(
                    d,
                    symbol,
                    target,
                    self.comment_path(d, comments),
                    Some(&mut map["definitions"][symbol]),
                    lines,
                    trace.rows(symbol, target),
                )
                .map_err(|mut e| {
                    e.source = Some(d.source.clone());
                    e
                })?;
                hash.update(text.as_bytes());
                lines += text.lines().count();
            }
            map["outputs"][target] = json!({"lines":lines, "sha256":hex(hash.finalize())});
        }
        Ok(map)
    }

    pub fn verify_netmap(&self, saved: &Value, comments: bool) -> Result<()> {
        self.compare_map(saved, self.netmap(comments)?)
    }

    /// A match requires the entire record, not just a digest copied from a
    /// previously valid output. No old locations are trusted for diagnostics.
    pub fn verify_rtl_map(&self, saved: &Value, comments: bool, simulation: bool) -> Result<()> {
        self.compare_map(saved, self.rtl_map(comments, simulation)?)
    }

    fn compare_map(&self, saved: &Value, current: Value) -> Result<()> {
        if current == *saved {
            return Ok(());
        }
        let d = &self.root().design;
        let stale = |at, message: String| {
            let mut error = Error::new(at, "E_STALE_MAP", message);
            error.source = Some(d.source.clone());
            error
        };
        // An old wiring contract can point directly at a changed return
        // connection even when the new design is perfectly well typed.
        if saved["top"] == self.top {
            let before = &saved["definitions"][&self.top]["signals"];
            let after = &current["definitions"][&self.top]["signals"];
            for s in &d.signals {
                if let Role::Output { drive } = s.role {
                    let old = &before[&s.name]["drivers"]["drive"]["references"];
                    let new = &after[&s.name]["drivers"]["drive"]["references"];
                    if old.is_array() && new.is_array() && old != new {
                        return Err(stale(
                            d.nodes[drive].at,
                            format!(
                                "{}.{} expected references {old}, found {new}",
                                self.top, s.name
                            ),
                        )
                        .in_instance(&self.top, &d.parameters));
                    }
                }
            }
        }
        // Prefer the first changed specialization over derived timing
        // fields (which also carry the current parameters).
        if saved["top"] == self.top {
            for (name, value) in &d.parameters {
                let old = &saved["definitions"][&self.top]["parameters"][name];
                if old.is_number() && old != &integer(value) {
                    return Err(stale(
                        d.at,
                        format!(
                            "{} parameter {name}: saved {old}, current {value}",
                            self.top
                        ),
                    ));
                }
            }
        }
        if saved["top"] == self.top && saved["images"] != current["images"] {
            for symbol in &self.order {
                let owner = &self.definitions[symbol].design;
                for memory in &owner.memories {
                    let Some(name) = &memory.image else { continue };
                    if saved["images"][name] != current["images"][name] {
                        let mut err = Error::new(
                            memory.init_at.unwrap_or(memory.at), "E_STALE_MAP",
                            format!("RTL map mismatch in images for {symbol}.{} (changed input {name:?})", memory.name)
                        );
                        err.source = Some(owner.source.clone());
                        return Err(err);
                    }
                }
            }
        }
        let field = [
            "format",
            "top",
            "options",
            "sources",
            "images",
            "timing_files",
            "timing",
            "paths",
            "definitions",
            "outputs",
        ]
        .into_iter()
        .find(|&key| current[key] != saved[key])
        .unwrap_or("fields");
        let changed_file = match field {
            "sources" => self
                .source_files()
                .map(|(path, _)| path)
                .find(|&path| current[field][path] != saved[field][path]),
            "timing_files" => self
                .external
                .iter()
                .enumerate()
                .find(|(i, _)| current[field][*i] != saved[field][*i])
                .map(|(_, (path, _))| path.as_str()),
            _ => None,
        };
        let mut message = format!("RTL map mismatch in {field} for {}", self.top);
        if let Some(path) = changed_file {
            message.push_str(&format!(" (changed input {path:?})"));
        }
        Err(stale(d.at, message))
    }
}

impl super::Rtl {
    pub(super) fn record(
        self,
        d: &Design,
        def: &mut Value,
        target: &str,
        preceding: usize,
    ) -> usize {
        let signals: BTreeMap<_, _> = d.signals.iter().map(|s| (s.name.as_str(), s)).collect();
        let mut line = preceding + 1;
        let mut line_start = 0;
        let mut last = 0;
        // All marked spans are single-line and in output order.
        for (start, end, site) in self.sites.unwrap() {
            for (offset, _) in self.text[last..start].match_indices('\n') {
                line_start = last + offset + 1;
                line += 1;
            }
            last = end;
            let mut loc =
                json!({"line":line,"column":start-line_start+1,"end_column":end-line_start+1});
            if !matches!(site, Site::Driver(..) | Site::MemoryPin(..)) {
                loc["name"] = json!(&self.text[start..end]);
            }
            let item = match site {
                Site::Module => &mut *def,
                Site::Memory(name) => &mut def["memories"][name],
                Site::MemoryPin(name, pin) => {
                    let (port, field) = match pin {
                        "ra" => ("read", "address"),
                        "re" => ("read", "enable"),
                        "wa" => ("write", "address"),
                        "we" => ("write", "enable"),
                        "mask" => ("write", "mask"),
                        "data" => ("write", "data"),
                        _ => unreachable!("unknown memory pin {pin}"),
                    };
                    &mut def["memories"][name][port][field]
                }
                Site::Signal(name) => &mut def["signals"][name],
                Site::Instance(name) => &mut def["instances"][name],
                Site::Pin(name, port) => &mut def["instances"][name]["pins"][port],
                Site::Generated(at, width, role) => {
                    let item = &mut def["generated"][&self.text[start..end]];
                    if item.is_null() {
                        *item = json!({"source":at,"role":role,"lsb":0,"msb":width-1});
                    }
                    item
                }
                Site::Driver(name, id) => {
                    let kind = match signals[name.as_str()].role {
                        Role::Reg { reset: Some(r), .. } if r == id => "reset",
                        Role::Reg { .. } => "next",
                        Role::Let { .. } => "bind",
                        Role::Output { .. } if d.latch.is_some() => "follow",
                        _ => "drive",
                    };
                    let item = &mut def["signals"][name]["drivers"][kind];
                    if item.is_null() {
                        *item = json!({"source":d.nodes[id].at,"references":references(d,id)});
                    }
                    item
                }
            };
            item[target] = loc;
        }
        self.text.lines().count()
    }
}
