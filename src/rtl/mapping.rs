//! Sidecar for the two RTL renderings. Offsets come from the emitter, never
//! from parsing generated comments. All graph indices stay local to this pass.
use crate::dump::{domains, hex, memories};
use crate::ir::{Design, Id, Op, ResetMode, Role, Signal, Type};
use crate::project::Build;
use crate::syntax::{Binding, Name};
use crate::{Error, Result, Span};
use serde_json::value::RawValue;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;

#[derive(Debug)]
pub(super) enum Site {
    Module,
    Memory(String),
    MemoryPin(String, &'static str),
    Signal(String),
    Driver(String, Id, &'static str),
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
            "stages":[format!("xumi${}$meta",s.name),s.name]
        });
    }
    item
}

type Texts = BTreeMap<String, String>;

/// A fresh netmap and its associated texts. Only the generator may supply
/// the reference for checking an external map, never another input file.
pub struct GeneratedNetmap<'a> {
    build: &'a Build,
    map: Value,
    texts: Texts,
}

impl GeneratedNetmap<'_> {
    pub fn map(&self) -> &Value {
        &self.map
    }

    pub fn texts(&self) -> &Texts {
        &self.texts
    }

    pub fn verify(&self, saved: crate::SavedMap) -> Result<()> {
        saved.verify_generated_netmap(self.build, &self.map)
    }

    pub fn into_parts(self) -> (Value, Texts) {
        (self.map, self.texts)
    }
}

/// A completed RTL pass. Delay the netlist extension until its position
/// in the request, so earlier diagnostics still belong to earlier targets.
pub struct MappedRtl<'a> {
    build: &'a Build,
    comments: bool,
    texts: Texts,
    map: Value,
}

impl MappedRtl<'_> {
    pub fn into_parts(self) -> (Value, Texts) {
        (self.map, self.texts)
    }

    /// Only freeze a separate copy when both maps are requested.
    pub fn encoded_map(&self) -> Result<Box<RawValue>> {
        serde_json::value::to_raw_value(&self.map)
            .map_err(|e| Error::new(self.build.root().design.at, "E_TARGET", e.to_string()))
    }

    pub fn into_netmap(mut self) -> Result<(Box<RawValue>, Texts)> {
        let netmap =
            self.build
                .encode_netmap(self.comments, self.map, &mut self.texts, |fields| {
                    serde_json::value::to_raw_value(fields)
                })?;
        Ok((netmap, self.texts))
    }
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
        let signals: Map<_, _> = d
            .signals
            .iter()
            .map(|s| (s.name.clone(), signal(d, s)))
            .collect();
        let expanded = self.definitions[symbol].expanded_pins.as_deref();
        let calls = expanded.is_none().then(|| {
            self.module(symbol)
                .blocks
                .iter()
                .flat_map(|b| &b.bindings)
                .filter_map(|binding| match binding {
                    Binding::Instance(call) => Some((call.name.text.as_str(), call)),
                    _ => None,
                })
                .collect::<BTreeMap<_, _>>()
        });
        let mut instances = Map::new();
        for call in &d.instances {
            let mut pins = Map::new();
            let mut add_input = |port: &Name, actual: Span| {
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
                        "source":port.at,"actual":actual,
                        "direction":"input", "references":refs
                    }),
                );
            };
            if let Some(expanded) = expanded {
                for (port, actual) in &expanded[&call.name] {
                    add_input(port, *actual);
                }
            } else {
                for (port, expr) in &calls.as_ref().unwrap()[call.name.as_str()].inputs {
                    add_input(port, expr.at);
                }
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
                // Xumi binds every return port implicitly at the call site.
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
        def["parameters"] = json!(d.parameter_values());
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
        self.map_outputs(comments, simulation, None, &mut Texts::new(), &[])
    }

    /// Retain only the dialects needed by the subsequent physical render.
    /// The map itself always covers both dialects and is snapshot-specific.
    pub fn cached_rtl_map(&self, comments: bool, targets: &[&str]) -> Result<Value> {
        self.map_outputs(comments, false, None, &mut Texts::new(), targets)
    }

    /// Render a single dialect and its explicitly single-target sidecar.
    pub fn rtl_with_map(
        &self,
        target: &str,
        comments: bool,
        simulation: bool,
    ) -> Result<(String, Value)> {
        self.pair(target, comments, simulation, true)
    }

    /// Fixed exports have always included the *two*-dialect map, even
    /// though only one of its renderings is shipped.
    pub fn rtl_with_dual_map(
        &self,
        target: &str,
        comments: bool,
        simulation: bool,
    ) -> Result<(String, Value)> {
        self.pair(target, comments, simulation, false)
    }

    fn pair(
        &self,
        target: &str,
        comments: bool,
        simulation: bool,
        single: bool,
    ) -> Result<(String, Value)> {
        let target = match target {
            "sv" | "rtl" => "sv",
            "v" => "v",
            _ => {
                return Err(Error::new(
                    self.root().design.at,
                    "E_TARGET",
                    "an RTL sidecar requires sv or v",
                ))
            }
        };
        let mut texts = Texts::from([(target.to_owned(), String::new())]);
        let map = self.map_outputs(
            comments,
            simulation,
            single.then_some(target),
            &mut texts,
            &[],
        )?;
        Ok((texts.remove(target).unwrap(), map))
    }

    // Retain only requested output bytes, never a second copy of a whole
    // project just to compute its map. Offset adjustment is per build.
    fn map_outputs(
        &self,
        comments: bool,
        simulation: bool,
        only: Option<&str>,
        texts: &mut Texts,
        retain: &[&str],
    ) -> Result<Value> {
        let mut definitions: Map<_, _> = self
            .order
            .iter()
            .map(|key| (key.clone(), self.origins(key)))
            .collect();
        let mut outputs = Map::new();
        for target in ["sv", "v"] {
            if only.is_some_and(|chosen| chosen != target) {
                continue;
            }
            let mut hash = Sha256::new();
            let mut lines = 0;
            let mut text = texts.get_mut(target);
            let cache = retain.contains(&target);
            for symbol in &self.order {
                // Reset pin augmentation does not change driver node IDs.
                let nodes = &self.definitions[symbol].design;
                let mut consume = |rtl: &super::Chunk| {
                    hash.update(rtl.text.as_bytes());
                    lines += rtl.record(nodes, &mut definitions[symbol], target, lines);
                    if let Some(output) = text.as_mut() {
                        output.push_str(&rtl.text);
                    }
                };
                if cache {
                    self.with_rendered(symbol, target, comments, simulation, true, consume)?;
                } else {
                    let d = &*self.output_design(symbol);
                    let rtl = super::render(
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
                    consume(&rtl);
                }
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
            "format":"xumi-rtl-map-v1","top":self.top,
            "options":{"source_comments":comments,"sim_rtl":simulation},
            "sources":sources, "paths":self.paths()
        });
        if let Some(target) = only {
            map["format"] = json!("xumi-rtl-target-map-v1");
            map["target"] = json!(target);
        }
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
        self.netmap_inner(comments, Trace::Json, &mut Texts::new())
    }

    /// Collect requested texts during the ordinary four-format rendering.
    pub fn netmap_with_outputs(
        &self,
        comments: bool,
        targets: &[&str],
    ) -> Result<GeneratedNetmap<'_>> {
        let mut texts = Texts::new();
        for &target in targets {
            if !matches!(target, "sv" | "v" | "rtlil" | "gates") {
                return Err(Error::new(
                    self.root().design.at,
                    "E_TARGET",
                    format!("unsupported netmap target {target}"),
                ));
            }
            texts.insert(target.to_owned(), String::new());
        }
        let map = self.netmap_inner(comments, Trace::Json, &mut texts)?;
        Ok(GeneratedNetmap {
            build: self,
            map,
            texts,
        })
    }

    /// Render in memory before the CLI opens its destination. Trace rows
    /// are sorted once and serialized directly, never expanded to Value.
    pub fn netmap_text(&self, comments: bool) -> Result<String> {
        let mut output = self.encode_netmap(
            comments,
            self.rtl_map(comments, false)?,
            &mut Texts::new(),
            |fields| serde_json::to_string_pretty(fields),
        )?;
        output.push('\n');
        Ok(output)
    }

    /// Encode directly into a JSON response without allocating a Value per
    /// gate and wire. The result is one JSON object, without a line break.
    pub fn netmap_json(&self, comments: bool) -> Result<Box<serde_json::value::RawValue>> {
        self.encode_netmap(
            comments,
            self.rtl_map(comments, false)?,
            &mut Texts::new(),
            |fields| serde_json::value::to_raw_value(fields),
        )
    }

    /// Run the same per-definition preflight as direct output, without
    /// allocating or rendering the netlist before a later mapping request.
    pub fn check_netlist(&self, target: &str) -> Result<()> {
        if !matches!(target, "rtlil" | "gates") {
            return Err(Error::new(
                self.root().design.at,
                "E_TARGET",
                "expected rtlil or gates",
            ));
        }
        for symbol in &self.order {
            let d = self.output_design(symbol);
            crate::rtlil::check(&d, target == "gates").map_err(|mut e| {
                e.source = Some(d.source.clone());
                e
            })?;
        }
        Ok(())
    }

    /// Called only for map-bearing sessions. The request is already
    /// validated for duplicate and unknown targets by the V1 decoder.
    pub fn mapped_rtl(&self, comments: bool, emit: &[String]) -> Result<MappedRtl<'_>> {
        let net = emit.iter().any(|t| t == "netmap");
        let mut texts = Texts::new();
        for target in emit {
            match target.as_str() {
                "sv" | "v" => (),
                "rtlil" | "gates" if net => (),
                _ => continue,
            }
            texts.insert(target.clone(), String::new());
        }
        // A map-only session must not pin either RTL file in memory. A ROM
        // image can expand to many megabytes of initialization statements.
        let retain: Vec<_> = emit.iter().map(String::as_str).collect();
        let map = self.map_outputs(comments, false, None, &mut texts, &retain)?;
        Ok(MappedRtl {
            build: self,
            comments,
            texts,
            map,
        })
    }

    fn encode_netmap<T>(
        &self,
        comments: bool,
        rtl: Value,
        texts: &mut Texts,
        encode: impl FnOnce(&Section<'_, Definitions<'_>>) -> serde_json::Result<T>,
    ) -> Result<T> {
        let mut tables = Tables::new();
        let map = self.extend_netmap(rtl, comments, Trace::Compact(&mut tables), texts)?;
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

    pub(crate) fn verify_owned_netmap(
        &self,
        mut saved: Value,
        comments: bool,
        texts: &mut Texts,
    ) -> Result<()> {
        let current = self.netmap_inner(comments, Trace::Verify(&mut saved), texts)?;
        self.compare_map(&saved, current)
    }

    fn netmap_inner(&self, comments: bool, trace: Trace<'_>, texts: &mut Texts) -> Result<Value> {
        let rtl = self.map_outputs(comments, false, None, texts, &[])?;
        self.extend_netmap(rtl, comments, trace, texts)
    }

    fn extend_netmap(
        &self,
        mut map: Value,
        comments: bool,
        mut trace: Trace<'_>,
        texts: &mut Texts,
    ) -> Result<Value> {
        map["format"] = json!("xumi-netmap-v1");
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
                if let Some(output) = texts.get_mut(target) {
                    output.push_str(&text);
                }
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

    pub(crate) fn verify_rtl_outputs(
        &self,
        saved: &Value,
        comments: bool,
        simulation: bool,
        texts: &mut Texts,
    ) -> Result<()> {
        let only = if saved["format"] == "xumi-rtl-target-map-v1" {
            match saved["target"].as_str() {
                Some(t @ ("sv" | "v")) if texts.keys().all(|key| key == t) => Some(t),
                _ => {
                    return Err(Error::new(
                        self.root().design.at,
                        "E_STALE_MAP",
                        "wrong single RTL map target",
                    ))
                }
            }
        } else {
            None
        };
        self.compare_map(
            saved,
            self.map_outputs(comments, simulation, only, texts, &[])?,
        )
    }

    fn compare_map(&self, saved: &Value, current: Value) -> Result<()> {
        if current == *saved {
            return Ok(());
        }
        self.map_mismatch(saved, &current, |key| current[key] == saved[key])
    }

    pub(crate) fn map_mismatch(
        &self,
        saved: &Value,
        current: &Value,
        same_field: impl Fn(&str) -> bool,
    ) -> Result<()> {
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
                        .in_instance(&self.top, &d.parameter_values()));
                    }
                }
            }
        }
        // Prefer the first changed specialization over derived timing
        // fields (which also carry the current parameters).
        if saved["top"] == self.top {
            for (name, value) in &d.parameter_values() {
                let old = &saved["definitions"][&self.top]["parameters"][name];
                if !old.is_null() && old != &json!(value) {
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
        .find(|&key| !same_field(key))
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

impl super::Chunk {
    pub(super) fn record(
        &self,
        d: &Design,
        def: &mut Value,
        target: &str,
        preceding: usize,
    ) -> usize {
        let mut line = preceding + 1;
        let mut line_start = 0;
        let mut last = 0;
        // All marked spans are single-line and in output order.
        for &(start, end, ref site) in self.sites.as_ref().expect("traced rendering") {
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
                    let (port, field) = match *pin {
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
                        *item = json!({"source":at,"role":role,"lsb":0,"msb":*width-1});
                    }
                    item
                }
                Site::Driver(name, id, kind) => {
                    let item = &mut def["signals"][name]["drivers"][*kind];
                    if item.is_null() {
                        *item = json!({"source":d.nodes[*id].at,"references":references(d,*id)});
                    }
                    item
                }
            };
            item[target] = loc;
        }
        // Every module ends in "endmodule\n"; the last marked token is
        // followed by at least that line. The prefix was counted above.
        line - preceding - 1 + self.text[last..].lines().count()
    }
}
