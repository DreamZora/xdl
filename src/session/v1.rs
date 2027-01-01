//! One complete manifest per line. Checked definitions and validated ORC stimuli may be reused.
mod bundle;
mod history;
mod stream;
use super::{images, libraries, parameters};
use crate::commands::assist::session::{Review, Session};
use crate::{extensions, source_key, vectors, Files};
pub use bundle::replay;
pub(crate) use bundle::{digest, reproduce};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, BufRead, Read, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use vectors::Expectations;
use xumi::{project::Project, Error, Span};

const VERSION: u32 = 1;
type Texts = BTreeMap<String, String>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    version: u32,
    #[serde(default, deserialize_with = "review")]
    review: Option<Box<Review>>,
    #[serde(default, deserialize_with = "project_request")]
    project: Option<Box<crate::commands::project::Request>>,
    #[serde(default)]
    capture: bool,
    #[serde(default)]
    stream_trace: bool,
    #[serde(default)]
    edit_history: bool,
    #[serde(default)]
    incremental: bool,
    // Metadata for deterministic generators. Replay uses the actual recorded rows.
    #[serde(default, rename = "seed")]
    _seed: u64,
    top: String,
    #[serde(default)]
    libs: Vec<String>,
    #[serde(default, deserialize_with = "libraries::deserialize")]
    libraries: libraries::Paths,
    #[serde(default)]
    library_roots: Vec<String>,
    #[serde(default)]
    extensions: Vec<String>,
    #[serde(default, deserialize_with = "path")]
    extension_lock: Option<String>,
    #[serde(default, deserialize_with = "overlays")]
    overlays: Option<BTreeMap<PathBuf, String>>,
    #[serde(default)]
    timing: Vec<String>,
    #[serde(default, deserialize_with = "images::deserialize")]
    images: images::Paths,
    #[serde(default, deserialize_with = "parameters")]
    params: xumi::Parameters,
    #[serde(default)]
    emit: Vec<String>,
    #[serde(default)]
    no_source_comments: bool,
    #[serde(default, deserialize_with = "path")]
    sim: Option<String>,
    #[serde(default, deserialize_with = "path")]
    events: Option<String>,
    #[serde(default, deserialize_with = "path")]
    engine: Option<String>,
}

// Derived struct decoders also accept positional arrays; require an
// object and preserve duplicate-field diagnostics from the typed decoder.
fn review<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Box<Review>>, D::Error> {
    let raw = <&serde_json::value::RawValue>::deserialize(d)?;
    if !raw.get().starts_with('{') {
        return Err(serde::de::Error::custom("expected a review object"));
    }
    serde_json::from_str(raw.get())
        .map(Some)
        .map_err(serde::de::Error::custom)
}

fn project_request<'de, D: Deserializer<'de>>(
    d: D,
) -> Result<Option<Box<crate::commands::project::Request>>, D::Error> {
    let raw = <&serde_json::value::RawValue>::deserialize(d)?;
    if !raw.get().starts_with('{') {
        return Err(serde::de::Error::custom("expected a project object"));
    }
    serde_json::from_str(raw.get())
        .map(Some)
        .map_err(serde::de::Error::custom)
}

// Unlike Option's default decoder, accept omission but not explicit null.
fn path<'de, D: Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
    String::deserialize(d).map(Some)
}

// Decode as a map without silently accepting duplicate editor buffers.
fn overlays<'de, D: Deserializer<'de>>(
    d: D,
) -> Result<Option<BTreeMap<PathBuf, String>>, D::Error> {
    use serde::de::{Error, MapAccess, Visitor};
    struct Buffers;
    impl<'de> Visitor<'de> for Buffers {
        type Value = BTreeMap<PathBuf, String>;

        fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
            f.write_str("an object mapping absolute source paths to text")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
            let mut paths = BTreeMap::new();
            while let Some((name, text)) = map.next_entry::<String, String>()? {
                let path = Path::new(&name);
                if !path.is_absolute()
                    || name.contains('\0')
                    || paths.insert(source_key(path), text).is_some()
                {
                    return Err(A::Error::custom(format!(
                        "invalid or repeated overlay path {name:?}"
                    )));
                }
            }
            Ok(paths)
        }
    }
    d.deserialize_map(Buffers).map(Some)
}

impl Request {
    fn parse(line: &[u8]) -> Result<Self, String> {
        if line.iter().find(|c| !c.is_ascii_whitespace()) != Some(&b'{') {
            return Err("expected a request object".into());
        }
        let mut req: Self = serde_json::from_slice(line).map_err(|e| e.to_string())?;
        req.edit_history |= req.incremental;
        if req.version != VERSION {
            return Err(format!("unsupported session version {}", req.version));
        }
        if req.project.is_some()
            && (req.review.is_some()
                || req.stimulus().is_some()
                || req.capture
                || req.stream_trace
                || req.edit_history
                || req.engine.is_some()
                || req.overlays.is_some()
                || req.extension_lock.is_some()
                || req.no_source_comments
                || !req.emit.is_empty()
                || !req.params.is_empty()
                || !req.timing.is_empty()
                || !req.images.is_empty()
                || !req.libs.is_empty()
                || !req.libraries.is_empty()
                || !req.library_roots.is_empty())
        {
            return Err("project takes its design and tests from the manifest".into());
        }
        if req.review.is_some()
            && (req.stimulus().is_some()
                || req.capture
                || !req.emit.is_empty()
                || !req.extensions.is_empty()
                || req.engine.is_some())
        {
            return Err("review accepts design inputs and overlays; put tests in its plan".into());
        }
        if req.capture && req.overlays.is_some() {
            return Err("overlays and capture are mutually exclusive".into());
        }
        // Bundles only freeze the source graph, not package manifests and
        // their private inputs. Reject this before opening any package.
        if req.capture && !req.extensions.is_empty() {
            return Err("capture cannot freeze extension packages".into());
        }
        if req.extension_lock.is_some() && req.extensions.is_empty() {
            return Err("extension_lock requires extensions".into());
        }
        if req.sim.is_some() && req.events.is_some() {
            return Err("sim and events are mutually exclusive".into());
        }
        if req.stream_trace && req.stimulus().is_none() {
            return Err("stream_trace requires sim or events".into());
        }
        if req.incremental && req.stimulus().is_none() {
            return Err("incremental requires sim or events".into());
        }
        if req.edit_history && req.stimulus().is_none() {
            return Err("edit_history requires sim or events".into());
        }
        vectors::select_engine(req.engine.as_deref(), req.stimulus().is_some())?;
        for root in &req.library_roots {
            libraries::validate_root(root)?;
        }
        for name in req.params.keys() {
            if !super::identifier(name) {
                return Err(format!("invalid parameter name {name:?}"));
            }
        }
        let mut inputs = BTreeSet::new();
        for input in req
            .sources()
            .chain(&req.timing)
            .chain(req.stimulus())
            .chain(&req.extension_lock)
            .chain(req.images.values())
        {
            if input.is_empty() || input == "-" || !inputs.insert(input) {
                return Err(format!("invalid or repeated file path {input:?}"));
            }
        }
        let mut targets = BTreeSet::new();
        for target in &req.emit {
            if target == "extension-lock" && req.extensions.is_empty() {
                return Err("extension-lock requires extensions".into());
            }
            if !matches!(
                target.as_str(),
                "sv" | "v"
                    | "ir"
                    | "sources"
                    | "source-graph"
                    | "extension-lock"
                    | "signature"
                    | "timing"
                    | "map"
                    | "netmap"
                    | "rtlil"
                    | "gates"
            ) || !targets.insert(target.as_str())
            {
                return Err(format!("invalid or repeated artifact {target:?}"));
            }
        }
        if req.no_source_comments
            && !targets
                .iter()
                .any(|&t| matches!(t, "sv" | "v" | "map" | "netmap" | "rtlil" | "gates"))
        {
            return Err("no_source_comments requires an RTL, netlist or mapping target".into());
        }
        Ok(req)
    }

    // Imported paths are discovered after request validation. Check both the
    // spelling and file identity, including aliases introduced between replays.
    fn import_check(&self) -> impl FnMut(&Input<'_>, &str) -> Result<(), String> + '_ {
        // Avoid an extra metadata read per file on legacy no-import requests.
        let mut aliases = None;
        let mut check = crate::import_guard(self.sources());
        move |kind, path| {
            if !matches!(kind, Input::Import(..)) {
                return Ok(());
            }
            let (data, ids) = aliases.get_or_insert_with(|| {
                let data: BTreeSet<_> = self
                    .timing
                    .iter()
                    .chain(self.stimulus())
                    .chain(&self.extension_lock)
                    .chain(self.images.values())
                    .map(String::as_str)
                    .collect();
                let ids: BTreeSet<_> = data.iter().filter_map(|p| crate::file_id(p).ok()).collect();
                (data, ids)
            });
            if data.contains(path)
                || (!ids.is_empty() && crate::file_id(path).is_ok_and(|id| ids.contains(&id)))
            {
                return Err(format!("source aliases another input {path:?}"));
            }
            check(path)
        }
    }

    fn check_image_paths(&self) -> Result<(), String> {
        images::distinct(
            &self.images,
            self.sources().chain(&self.timing).chain(self.stimulus()),
        )
    }

    fn overlay(&self, name: &str) -> io::Result<Option<&String>> {
        let Some(buffers) = &self.overlays else {
            return Ok(None);
        };
        Ok(buffers.get(&source_key(&std::path::absolute(name)?)))
    }

    fn sources(&self) -> impl Iterator<Item = &String> {
        std::iter::once(&self.top).chain(&self.libs)
    }

    fn stimulus(&self) -> Option<&String> {
        self.sim.as_ref().or(self.events.as_ref())
    }
}

enum Input<'a> {
    Source,
    Import(&'a str, Span),
    Timing,
    Data,
    Stimulus,
}

struct Snapshot<'a> {
    selection: libraries::Selection<'a>,
    sources: Texts,
    timing: Texts,
    images: Texts,
    stimulus: Option<String>,
}

impl<'a> Snapshot<'a> {
    fn read(req: &'a Request, buffer: &mut String) -> Result<Self, Value> {
        let mut check_import = req.import_check();
        let mut selected = BTreeSet::new();
        let snapshot = Snapshot::load(
            req,
            |name, caller, at| {
                req.overlay(name)
                    .and_then(|buffer| {
                        if buffer.is_some() {
                            Ok(true)
                        } else {
                            libraries::probe(name)
                        }
                    })
                    .map_err(|e| {
                        let mut reply = failure("E_IO", &format!("{name}: {e}"));
                        reply["diagnostic"]["primary"] = location(caller, at);
                        reply
                    })
            },
            |kind, name| {
                let constraint = matches!(kind, Input::Timing);
                let io_error = |e: io::Error| {
                    let code = if constraint { "E_TIMING_FILE" } else { "E_IO" };
                    let mut reply = failure(code, &format!("{name}: {e}"));
                    reply["diagnostic"]["primary"] =
                        json!({"file":name,"line":1,"column":1,"end_column":1});
                    if let Input::Import(parent, at) = kind {
                        reply["diagnostic"]["secondary"] = location(parent, at);
                    }
                    reply
                };
                check_import(&kind, name).map_err(|e| failure("E_REQUEST", &e))?;
                if matches!(kind, Input::Source | Input::Import(..)) {
                    if let Some(buffer) = req.overlay(name).map_err(io_error)? {
                        return Ok(buffer.clone());
                    }
                }
                // A saved manifest must be unambiguous without the original filesystem.
                if constraint && !selected.insert(std::fs::canonicalize(name).map_err(io_error)?) {
                    return Err(failure(
                        "E_REQUEST",
                        &format!("duplicate timing file {name}"),
                    ));
                }
                // Reuse pages, never contents: even an unchanged path can
                // change between requests. Keep image reads separate.
                if matches!(kind, Input::Stimulus) && buffer.capacity() != 0 {
                    buffer.clear();
                    std::fs::File::open(name)
                        .and_then(|mut file| file.read_to_string(buffer))
                        .map_err(io_error)?;
                    return Ok(std::mem::take(buffer));
                }
                std::fs::read_to_string(name).map_err(io_error)
            },
        )?;
        if snapshot.sources.len() == 1 + req.libs.len() {
            crate::check_source_aliases(&snapshot.sources).map_err(|e| failure("E_REQUEST", &e))?;
        }
        Ok(snapshot)
    }

    fn load<E>(
        req: &'a Request,
        exists: impl FnMut(&str, &str, Span) -> Result<bool, E>,
        mut read: impl FnMut(Input<'_>, &str) -> Result<String, E>,
    ) -> Result<Self, E> {
        let mut sources = Texts::new();
        for path in req.sources() {
            sources.insert(path.clone(), read(Input::Source, path)?);
        }
        let selection = libraries::Selection::load(
            &mut sources,
            &req.libraries,
            &req.library_roots,
            exists,
            |p, parent, at| read(Input::Import(parent, at), p),
        )?;
        let mut timing = Texts::new();
        for path in &req.timing {
            timing.insert(path.clone(), read(Input::Timing, path)?);
        }
        let mut images = Texts::new();
        for (name, path) in &req.images {
            images.insert(name.clone(), read(Input::Data, path)?);
        }
        Ok(Self {
            selection,
            sources,
            timing,
            images,
            stimulus: req
                .stimulus()
                .map(|p| read(Input::Stimulus, p))
                .transpose()?,
        })
    }

    fn build<'p>(
        &self,
        project: &'p mut Project,
        req: &Request,
    ) -> xumi::Result<&'p xumi::project::Build> {
        let timing: Vec<_> = self
            .timing
            .iter()
            .map(|(p, t)| (p.as_str(), t.as_str()))
            .collect();
        project.build_configured_ref(
            &self.sources,
            &req.top,
            &req.params,
            &timing,
            &self.images,
            &self.selection.bindings,
        )
    }

    fn execute<'p, W: Write>(
        &self,
        project: &'p mut Project,
        req: &Request,
        mut artifacts: BTreeMap<String, Artifact>,
        expectations: Expectations,
        cache: Option<&mut history::Cache>,
        begin: impl FnOnce() -> W,
    ) -> xumi::Result<Success<'p>> {
        if let Some(err) = &self.selection.error {
            return Err(err.clone());
        }
        let build = self.build(project, req)?;
        let mut plan_reused = false;
        let mut edit = None;
        let result = (|| {
            let dual = req.emit.iter().any(|t| t == "map");
            let net = req.emit.iter().any(|t| t == "netmap");
            let mapped = dual || net;
            let mut pending = None;
            for target in &req.emit {
                if (mapped || !req.extensions.is_empty()) && artifacts.contains_key(target) {
                    continue;
                }
                let artifact = match target.as_str() {
                    "map" | "netmap" | "sv" | "v" if mapped => {
                        if pending.is_none() {
                            pending = Some(build.mapped_rtl(!req.no_source_comments, &req.emit)?);
                        }
                        if net && target != "netmap" {
                            continue;
                        }
                        let batch = pending.take().unwrap();
                        let texts = if net {
                            if dual {
                                artifacts
                                    .insert("map".into(), Artifact::Encoded(batch.encoded_map()?));
                            }
                            let (map, texts) = batch.into_netmap()?;
                            artifacts.insert("netmap".into(), Artifact::Encoded(map));
                            texts
                        } else {
                            let (map, texts) = batch.into_parts();
                            artifacts.insert("map".into(), Artifact::Data(map));
                            texts
                        };
                        for (key, text) in texts {
                            artifacts.insert(key, Artifact::Data(Value::String(text)));
                        }
                        continue;
                    }
                    // Preserve the first error if a netlist precedes its map.
                    // The text itself will be collected by the mapped pass.
                    "rtlil" | "gates" if net => {
                        build.check_netlist(target)?;
                        continue;
                    }
                    "sources" | "source-graph" => {
                        Artifact::Data(self.selection.inventory(&self.sources, target)?)
                    }
                    _ => Artifact::Data(Files::artifact(
                        self.sources.len() == 1,
                        build,
                        target,
                        !req.no_source_comments,
                        false,
                    )?),
                };
                artifacts.insert(target.clone(), artifact);
            }
            if let Some(text) = &self.stimulus {
                let events = req.events.is_some();
                let mut fragments = None;
                let run = |selected: &xumi::project::Build,
                           inputs: Option<&mut vectors::ReplayCache>| {
                    let plan = if req.incremental {
                        let (plan, stats) = selected.incremental_simulation_plan(events)?;
                        fragments = Some(stats);
                        plan
                    } else {
                        selected.simulation_plan()?
                    };
                    let bytes = begin();
                    if req.engine.as_deref() == Some("orc") {
                        let hit = vectors::has_orc(plan, events);
                        let mut out = vectors::Trace::new(bytes, std::num::NonZeroUsize::MIN);
                        vectors::orc_snapshot(plan, events, text, &mut out, expectations, inputs)?;
                        Ok(hit)
                    } else {
                        let hit = fragments
                            .as_ref()
                            .map_or_else(|| plan.has_program(events), |s| !s.linked);
                        vectors::planned_with_expectations(
                            plan,
                            events,
                            text,
                            bytes,
                            expectations,
                        )?;
                        Ok(hit)
                    }
                };
                match cache {
                    Some(c) if req.edit_history => {
                        let (hit, mut report) =
                            c.replay(build, &self.selection.bindings, req, run)?;
                        if let Some(stats) = fragments {
                            report.add_fragments(stats, hit);
                        }
                        plan_reused = hit;
                        edit = Some(report);
                    }
                    _ => plan_reused = run(build, cache.map(|c| &mut c.ordinary))?,
                }
            }
            Ok(())
        })();
        result.map_err(|mut e: Error| {
            let context = e.context_mut();
            context.instance.get_or_insert_with(|| build.top.clone());
            context
                .parameters
                .get_or_insert_with(|| build.root().design.parameter_values());
            if let (Some(path), Some(text), Some(index)) = (
                req.stimulus(),
                &self.stimulus,
                context
                    .event
                    .as_ref()
                    .and_then(|event| event["index"].as_u64()),
            ) {
                let line = index as usize;
                let width = text
                    .lines()
                    .nth(line - 1)
                    .unwrap_or_default()
                    .chars()
                    .count();
                context.secondary.get_or_insert_with(|| {
                    (
                        path.clone(),
                        Span {
                            line,
                            column: 1,
                            end_column: width + 1,
                        },
                    )
                });
            }
            e
        })?;
        Ok(Success {
            build,
            artifacts,
            edit,
            notices: build.notices(),
            ok: true,
            plan_reused,
            rebuilt: &build.rebuilt,
            reused: &build.reused,
            timing_rebound: build.timing_rebound,
            top: &build.top,
            version: VERSION,
        })
    }
}

#[derive(Serialize)]
#[serde(untagged)]
enum Artifact {
    Data(Value),
    Encoded(Box<serde_json::value::RawValue>),
}

// Keep the V1 wire order without turning the borrowed snapshot into a second
// object tree. No reference survives the current reply.
#[derive(Serialize)]
struct Success<'a> {
    // Kept only for in-process inspection. Not part of the V1 response.
    #[serde(skip)]
    build: &'a xumi::project::Build,
    artifacts: BTreeMap<String, Artifact>,
    #[serde(skip_serializing_if = "Option::is_none")]
    edit: Option<Box<history::Report>>,
    #[serde(skip_serializing_if = "<[_]>::is_empty")]
    notices: &'a [xumi::ParameterNotice],
    ok: bool,
    plan_reused: bool,
    rebuilt: &'a [String],
    reused: &'a [String],
    timing_rebound: bool,
    top: &'a str,
    version: u32,
}

fn location(file: &str, at: Span) -> Value {
    json!({"file":file,"line":at.line,"column":at.column,"end_column":at.end_column})
}

fn failure(code: &str, message: &str) -> Value {
    json!({"version":VERSION,"ok":false,"diagnostic":{
        "code":code,"message":message,"primary":null,"secondary":null,
        "instance":null,"params":{},"event":null}})
}

// The driver keeps file and import-site context in its CLI text. Only
// publish a JSON location if it agrees with an actual graph edge.
fn scope_failure(message: &str, graph: &Value) -> Value {
    for file in graph["files"].as_array().into_iter().flatten() {
        if let Some(path) = file["path"].as_str() {
            if message
                .strip_prefix(path)
                .is_some_and(|s| s.starts_with(": E_CHANGED: "))
            {
                let mut reply = failure("E_CHANGED", message);
                reply["diagnostic"]["primary"] =
                    json!({"file":path,"line":1,"column":1,"end_column":1});
                return reply;
            }
        }
    }
    let mut reply = failure("E_EXTENSION", message);
    for key in ["bindings", "relative_bindings"] {
        for edge in graph[key].as_array().into_iter().flatten() {
            let Some(path) = edge["source"].as_str() else {
                continue;
            };
            let Some(site) = message.strip_prefix(path) else {
                continue;
            };
            let line = &edge["line"];
            let column = &edge["column"];
            if site.starts_with(&format!(":{line}:{column}: E_EXTENSION: ")) {
                reply["diagnostic"]["primary"] = json!({"file":path, "line":line,
                    "column":column, "end_column":column});
                return reply;
            }
        }
    }
    reply
}

fn diagnostic(req: &Request, error: Error) -> Value {
    let mut reply = failure(error.code, &error.message);
    let d = &mut reply["diagnostic"];
    d["primary"] = location(images::source(&req.images, &req.top, &error), error.at);
    let context = error.context.unwrap_or_default();
    if let Some((file, at)) = &context.secondary {
        d["secondary"] = location(file, *at);
    }
    d["instance"] = context.instance.map_or(Value::Null, Value::String);
    d["event"] = context.event.unwrap_or(Value::Null);
    d["params"] = json!(context.parameters.as_ref().unwrap_or(&req.params));
    reply
}

fn request(
    project: &mut Project,
    cache: &mut history::Cache,
    reviews: &mut Option<Box<Session>>,
    workspace: &mut Option<Box<Project>>,
    line: &[u8],
    out: &mut impl Write,
) -> io::Result<bool> {
    let mut req = match Request::parse(line) {
        Ok(req) => req,
        Err(message) => {
            stream::buffered(out, &failure("E_REQUEST", &message), None)?;
            return Ok(false);
        }
    };
    if let Some(selection) = req.project.take() {
        // Do not evict the last ordinary source build or a review draft.
        let response = selection.execute(
            &req.top,
            &req.extensions,
            workspace.get_or_insert_with(Box::default),
        );
        let reply = match response {
            Ok(project) => json!({"version":VERSION,"ok":true,"project":project}),
            Err(mut error) => {
                let mut reply = failure(
                    error["code"].as_str().unwrap(),
                    error["message"].as_str().unwrap(),
                );
                if let Some(diagnostic) = error["diagnostic"].as_object_mut() {
                    reply["diagnostic"]
                        .as_object_mut()
                        .unwrap()
                        .append(diagnostic);
                }
                for key in ["unit", "test", "changed"] {
                    if let Some(value) = error.get_mut(key) {
                        reply["diagnostic"][key] = value.take();
                    }
                }
                reply
            }
        };
        stream::buffered(out, &reply, None)?;
        return Ok(reply["ok"] == true);
    }
    if let Some(review) = req.review.take() {
        let design = crate::DesignArgs {
            libs: req.libs,
            params: req.params,
            libraries: req.libraries,
            timing: req.timing.into_iter().collect(),
            images: req.images,
            library_roots: req.library_roots,
            ..Default::default()
        };
        let response = reviews.get_or_insert_with(Box::default).request(
            *review,
            req.top,
            design,
            req.overlays.unwrap_or_default(),
        );
        let mut report = match response {
            Ok(mut result) => {
                let rejected = result["review"]["status"] == "rejected";
                result["ok"] = json!(!rejected);
                if rejected {
                    result["diagnostic"] =
                        failure("E_REVIEW", "draft failed review")["diagnostic"].take();
                }
                result
            }
            Err(mut diagnostic) => {
                let mut result = failure("E_REVIEW", "invalid review");
                result["diagnostic"]
                    .as_object_mut()
                    .unwrap()
                    .append(diagnostic.as_object_mut().expect("review diagnostic"));
                result
            }
        };
        report["version"] = json!(VERSION);
        stream::buffered(out, &report, None)?;
        return Ok(report["ok"] == true);
    }
    cache.ordinary.begin_request();
    let mut writer = Some(out);
    let mut live = None;
    let mut trace = None;
    let fields = (|| {
        let project = project; // Move the exclusive borrow into this one-shot request.
        req.check_image_paths()
            .map_err(|e| failure("E_REQUEST", &e))?;
        let registry = extensions::load(&req.extensions, &mut req.libraries)
            .map_err(|e| failure("E_EXTENSION", &e))?;
        if let Some(registry) = &registry {
            if let Some(lock) = &req.extension_lock {
                registry.check_lock(lock).map_err(|e| {
                    let mut reply = failure("E_LOCK", &e);
                    reply["diagnostic"]["primary"] =
                        json!({"file":lock,"line":1,"column":1,"end_column":1});
                    reply
                })?;
            }
            registry
                .check_sources(req.sources())
                .map_err(|e| failure("E_EXTENSION", &e))?;
        }
        let mut snapshot = Snapshot::read(&req, &mut cache.buffer)?;
        // Validate before touching the incremental project or starting a trace.
        // Reuse the exact graph that was checked if it was also requested.
        let mut artifacts = BTreeMap::new();
        if let Some(registry) = registry {
            if let Some(err) = &snapshot.selection.error {
                return Err(diagnostic(&req, err.clone()));
            }
            let graph = snapshot
                .selection
                .inventory(&snapshot.sources, "source-graph")
                .map_err(|e| diagnostic(&req, e))?;
            registry
                .validate(&graph)
                .map_err(|e| scope_failure(&e, &graph))?;
            if req.emit.iter().any(|s| s == "source-graph") {
                artifacts.insert("source-graph".into(), Artifact::Data(graph));
            }
            if req.emit.iter().any(|s| s == "extension-lock") {
                artifacts.insert("extension-lock".into(), Artifact::Data(registry.lock));
            }
        }
        if !req.edit_history {
            cache.forget_edits();
        }
        let result = if req.stream_trace {
            snapshot.execute(
                project,
                &req,
                artifacts,
                Expectations::Check,
                Some(cache),
                || {
                    live.insert(stream::Array::new(
                        writer.take().expect("first trace"),
                        req.capture,
                    ))
                },
            )
        } else {
            snapshot.execute(
                project,
                &req,
                artifacts,
                Expectations::Check,
                Some(cache),
                || trace.insert(stream::Buffered::default()),
            )
        };
        // A failing capture takes ownership of the exact input text.
        // Retain at most 1 MiB of scratch storage for subsequent reads.
        if result.is_ok() || !req.capture {
            if let Some(mut text) = snapshot.stimulus.take().filter(|s| s.capacity() <= 1 << 20) {
                text.clear();
                cache.buffer = text;
            }
        }
        result.map_err(|e| {
            let mut reply = diagnostic(&req, e);
            if req.capture {
                let prefix = match &live {
                    Some(array) => array.prefix.as_ref().map(stream::Prefix::hex),
                    None => trace.as_ref().map(stream::Buffered::digest),
                };
                reply["bundle"] =
                    bundle::capture(&req, line, snapshot, &reply["diagnostic"], prefix);
            }
            reply
        })
    })();
    let success = fields.is_ok();
    if let Some(array) = live {
        let value = match fields {
            Ok(reply) => serde_json::to_value(reply)?,
            Err(diagnostic) => diagnostic,
        };
        array.finish(&value)?;
    } else {
        let out = writer.expect("buffered response");
        match fields {
            Ok(reply) => stream::buffered(out, &reply, trace)?,
            Err(diagnostic) => stream::buffered(out, &diagnostic, trace)?,
        }
    }
    Ok(success)
}

pub fn run() -> io::Result<ExitCode> {
    let mut project = Project::default();
    let mut cache = history::Cache::default();
    let mut reviews = None;
    let mut workspace = None;
    let mut out = io::stdout().lock();
    let mut status = ExitCode::SUCCESS;
    let mut input = io::stdin().lock();
    let mut line = Vec::new();
    while input.read_until(b'\n', &mut line)? != 0 {
        let bytes = line.strip_suffix(b"\n").unwrap_or(&line);
        if !request(
            &mut project,
            &mut cache,
            &mut reviews,
            &mut workspace,
            bytes,
            &mut out,
        )? {
            status = ExitCode::FAILURE;
        }
        writeln!(out)?;
        out.flush()?;
        line.clear();
        // Do not retain a one-off large overlay for the life of the session.
        if line.capacity() > 64 * 1024 {
            line = Vec::new();
        }
    }
    Ok(status)
}

/// A single immutable load for the checked prefix, complete replay and bundle.
/// No user-facing V1 request can disable expectation checks.
pub(crate) struct Inspection {
    pub wiring: Option<xumi::project::Build>,
    pub build: xumi::project::Build,
    pub sources: Value,
    pub ir: Value,
    pub rows: Vec<Value>,
    pub trace: Vec<Value>,
    pub diagnostic: Value,
    pub bundle: Option<Value>,
}

pub(crate) fn inspect(
    project: &mut Project,
    payload: &Value,
    check_wiring: bool,
    validate: impl FnOnce(&Value, &Texts, &Texts, Option<&str>) -> Result<(), Value>,
) -> Result<Inspection, Value> {
    let line = payload.to_string();
    let request_error = |e: String| failure("E_REQUEST", &e)["diagnostic"].take();
    let req = Request::parse(line.as_bytes()).map_err(request_error)?;
    if req.project.is_some() {
        return Err(request_error("inspection expects a source request".into()));
    }
    req.check_image_paths().map_err(request_error)?;
    let snapshot =
        Snapshot::read(&req, &mut String::new()).map_err(|mut e| e["diagnostic"].take())?;
    let error = |e| diagnostic(&req, e)["diagnostic"].take();
    if let Some(e) = &snapshot.selection.error {
        return Err(error(e.clone()));
    }
    let sources = snapshot
        .selection
        .inventory(&snapshot.sources, "sources")
        .map_err(error)?;
    validate(
        &sources,
        &snapshot.images,
        &snapshot.timing,
        snapshot.stimulus.as_deref(),
    )?;

    let mut checked = Vec::new();
    let mut trace = Vec::new();
    let (mut result, diagnostic) = match snapshot.execute(
        project,
        &req,
        BTreeMap::new(),
        Expectations::Check,
        None,
        || &mut checked,
    ) {
        Ok(reply) => {
            trace = std::mem::take(&mut checked);
            (reply, Value::Null)
        }
        Err(e) if e.code == "E_MISMATCH" => {
            let reply = snapshot
                .execute(
                    project,
                    &req,
                    BTreeMap::new(),
                    Expectations::Observe,
                    None,
                    || &mut trace,
                )
                .map_err(error)?;
            if !trace.starts_with(&checked) {
                return Err(request_error(
                    "checked and full replay prefixes differ".into(),
                ));
            }
            (reply, error(e))
        }
        Err(e) => return Err(error(e)),
    };
    let Some(Artifact::Data(ir)) = result.artifacts.remove("ir") else {
        return Err(request_error("inspection requires IR".into()));
    };
    let decode = |text: &str| {
        text.lines()
            .map(|line| serde_json::from_str(line).map_err(|e| request_error(e.to_string())))
            .collect::<Result<Vec<Value>, Value>>()
    };
    let rows = decode(snapshot.stimulus.as_deref().unwrap_or_default())?;
    let trace = decode(std::str::from_utf8(&trace).expect("encoded JSONL"))?;
    // Only driver contracts need the pre-fusion expressions. Rebuild
    // from the same immutable overlay, never from a second filesystem read.
    let wiring = if check_wiring && result.build.has_array_views() {
        Some(
            snapshot
                .build(&mut Project::for_wiring(), &req)
                .map_err(error)?
                .clone(),
        )
    } else {
        None
    };
    let bundle = (req.capture && !diagnostic.is_null()).then(|| {
        bundle::capture(
            &req,
            line.as_bytes(),
            snapshot,
            &diagnostic,
            Some(digest(&checked)),
        )
    });
    Ok(Inspection {
        wiring,
        build: result.build.clone(),
        sources,
        ir,
        rows,
        trace,
        diagnostic,
        bundle,
    })
}
