//! Read-only catalog queries on a single in-memory import snapshot.
use crate::{deliver, images, import_guard, libraries, read_source, DesignArgs};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use xumi::project::{source_path, valid_library_key, Project};

const HELP: &str = "Usage: xumi catalog list [KEY...]
       xumi catalog show KEY.MODULE [-P NAME=VALUE] [--type T=WORD] [--image NAME=FILE]
       xumi catalog check [KEY...] [--image NAME=FILE]
       xumi catalog select KEY... [--toml DIR]
Supply --catalog FILE or --library KEY=FILE (repeatable), or --std --library-root DIR
for DIR/catalog.toml. With explicit keys, --library-root DIR resolves imports as
for ordinary builds. Use --json for machine-readable output instead of --toml.
list reads headers only; check elaborates default parameters with explicit catalog
[samples] for generic exports. WORD may be bit, uint[N] or sint[N].";

// This path is never opened. All inputs from disk have absolute paths.
const PROBE: &str = "<catalog>";

fn failure(code: &str, message: impl ToString) -> String {
    json!({"status":"failed","code":code,"message":message.to_string()}).to_string()
}

fn catalog_error(message: impl ToString) -> String {
    failure("E_CATALOG", message)
}

fn library_error(message: impl ToString) -> String {
    failure("E_LIBRARY", message)
}

type Types = BTreeMap<String, String>;
type Samples = BTreeMap<String, Types>;

fn valid_type_argument(name: &str, value: &str) -> bool {
    !name.contains('.') && valid_library_key(name) && !value.is_empty()
}

#[cfg(feature = "named-data")]
fn word(raw: &str) -> Option<xumi::ir::Type> {
    use xumi::ir::Type;
    if raw == "bit" {
        return Some(Type::Bit);
    }
    let (kind, digits) = raw.strip_suffix(']')?.split_once('[')?;
    if !digits.bytes().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let width = digits.parse().ok()?;
    match kind {
        "uint" => Some(Type::Uint(width)),
        "sint" => Some(Type::Sint(width)),
        _ => None,
    }
}

fn pairs(types: &Types) -> String {
    types
        .iter()
        .map(|(k, v)| format!("{k}={v}"))
        .collect::<Vec<_>>()
        .join(", ")
}

fn load_map(
    file: &Path,
    entries: &mut libraries::Paths,
    samples: &mut Samples,
) -> Result<(), String> {
    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Manifest {
        libraries: BTreeMap<String, toml::Value>,
        #[serde(default)]
        samples: Samples,
    }
    let text = std::fs::read_to_string(file)
        .map_err(|e| catalog_error(format!("{}: {e}", file.display())))?;
    let map: Manifest =
        toml::from_str(&text).map_err(|e| catalog_error(format!("{}: {e}", file.display())))?;
    for (member, types) in map.samples {
        let own_key = member
            .rsplit_once('.')
            .is_some_and(|(key, _)| map.libraries.contains_key(key));
        if !own_key
            || !valid_library_key(&member)
            || types.is_empty()
            || types
                .iter()
                .any(|(name, value)| !valid_type_argument(name, value))
        {
            return Err(catalog_error(format!(
                "{}: invalid type sample for {member}",
                file.display()
            )));
        }
        samples.insert(member, types);
    }
    for (key, entry) in map.libraries {
        let path = entry
            .as_str()
            .filter(|s| Path::new(s).is_relative())
            .ok_or_else(|| {
                library_error(format!(
                    "{}: quote the key and use a relative path for {key}",
                    file.display()
                ))
            })?;
        let index = crate::containing_dir(file).join(path);
        libraries::add(entries, &key, index.to_str().expect("UTF-8 catalog path"))
            .map_err(library_error)?;
    }
    Ok(())
}

#[derive(Default, serde::Serialize)]
struct Library<'a> {
    name: &'a str,
    source: &'a str,
    sha256: &'a str,
    exports: BTreeMap<&'a str, Export<'a>>,
}

#[derive(serde::Serialize)]
struct Export<'a> {
    source: &'a str,
    sha256: &'a str,
}

type Groups<'a> = BTreeMap<&'a str, Library<'a>>;

struct Request {
    action: String,
    args: DesignArgs,
    keys: Vec<String>,
    member: Option<String>,
    json: bool,
    toml: Option<String>,
    samples: Samples,
    types: Types,
}

impl Request {
    fn parse(action: String, mut flags: impl Iterator<Item = String>) -> Result<Self, String> {
        let mut args = DesignArgs::default();
        let mut keys = Vec::new();
        let mut json = false;
        let mut toml = None;
        let mut std = false;
        let mut samples = Samples::new();
        let mut types = Types::new();
        while let Some(arg) = flags.next() {
            let mut take = || {
                flags
                    .next()
                    .ok_or_else(|| format!("missing value for {arg}"))
            };
            match arg.as_str() {
                "--std" => std = true,
                "--json" if toml.is_none() => json = true,
                "--toml" if action == "select" && !json && toml.is_none() => {
                    toml = Some(take().map_err(catalog_error)?)
                }
                "--catalog" => load_map(
                    Path::new(&take().map_err(catalog_error)?),
                    &mut args.libraries,
                    &mut samples,
                )?,
                "--library" | "--library-root" => {
                    args.option(&arg, take).map_err(library_error)?;
                }
                "--type" if action == "show" => {
                    let binding = take().map_err(catalog_error)?;
                    let Some((name, value)) = binding.split_once('=') else {
                        return Err(catalog_error("expected --type NAME=WORD"));
                    };
                    if !valid_type_argument(name, value)
                        || types.insert(name.into(), value.into()).is_some()
                    {
                        return Err(catalog_error(format!(
                            "invalid or duplicate type argument {name}"
                        )));
                    }
                }
                "-P" if action == "show" => {
                    args.option(&arg, take)
                        .map_err(|e| failure("E_SIGNATURE", e))?;
                }
                "--image" if matches!(action.as_str(), "show" | "check") => {
                    args.option(&arg, take)
                        .map_err(|e| failure("E_SIGNATURE", e))?;
                }
                key if !key.starts_with('-') => keys.push(arg),
                _ => return Err(catalog_error(format!("unexpected {arg}\n{HELP}"))),
            }
        }
        if std {
            let [root] = &args.library_roots[..] else {
                return Err(catalog_error("--std requires one --library-root DIR"));
            };
            load_map(
                &Path::new(root).join("catalog.toml"),
                &mut args.libraries,
                &mut samples,
            )?;
            args.library_roots.clear();
        }
        if args.libraries.is_empty() && args.library_roots.is_empty() {
            return Err(catalog_error(
                "supply --catalog FILE, --library KEY=FILE or --library-root DIR",
            ));
        }
        let mut member = None;
        match action.as_str() {
            "show" if keys.len() == 1 => {
                let item = keys.pop().unwrap();
                let (key, name) = item
                    .rsplit_once('.')
                    .ok_or_else(|| library_error("expected KEY.MODULE"))?;
                if !valid_library_key(name) {
                    return Err(library_error("expected KEY.MODULE"));
                }
                keys.push(key.to_owned());
                member = Some(item);
            }
            "select" if !keys.is_empty() => (),
            "list" | "check" => {
                if keys.is_empty() {
                    keys.extend(args.libraries.keys().cloned());
                    if keys.is_empty() {
                        return Err(catalog_error("name the keys to load from --library-root"));
                    }
                }
            }
            _ => return Err(catalog_error(HELP)),
        }
        let mut seen = BTreeSet::new();
        for key in &keys {
            if !valid_library_key(key) || !seen.insert(key) {
                return Err(library_error(format!(
                    "invalid or duplicate library {key:?}"
                )));
            }
            if args.library_roots.is_empty() && !args.libraries.contains_key(key) {
                return Err(library_error(format!("{key}: no binding supplied")));
            }
        }
        // Do not canonicalize symlinks: member paths are relative to the named index.
        for path in args.libraries.values_mut().chain(&mut args.library_roots) {
            let full = std::path::absolute(&*path).map_err(catalog_error)?;
            *path = source_path(
                full.to_str()
                    .ok_or_else(|| catalog_error("non-UTF-8 path"))?,
            );
        }
        Ok(Self {
            action,
            args,
            keys,
            member,
            json,
            toml,
            samples,
            types,
        })
    }

    fn query(&self) -> Result<Value, String> {
        // The same indexer as a real importing module checks transitive bindings,
        // ownership, cycles and private siblings. Aliases permit reserved key tails.
        let mut importer = String::new();
        for (i, key) in self.keys.iter().enumerate() {
            writeln!(importer, "import {key} as Lib{i}").unwrap();
        }
        importer.push_str("module CatalogProbe(in unused:bit) {}");
        let mut files = BTreeMap::from([(PROBE.to_owned(), importer)]);
        let mut guard = import_guard(std::iter::empty());
        let selection = libraries::Selection::load(
            &mut files,
            &self.args.libraries,
            &self.args.library_roots,
            |path, _, _| {
                libraries::probe(path).map_err(|e| failure("E_IO", format!("{path}: {e}")))
            },
            |path, _, _| {
                guard(path).map_err(library_error)?;
                read_source(path).map_err(|e| failure("E_IO", e))
            },
        )?;
        let diagnostic = |e: xumi::Error| {
            failure(
                e.code,
                format!(
                    "{}:{}:{}: {}",
                    e.source.as_deref().unwrap_or(PROBE),
                    e.at.line,
                    e.at.column,
                    e.message
                ),
            )
        };
        if let Some(e) = selection.error {
            return Err(diagnostic(e));
        }
        let graph = selection.inventory(&files, "sources").map_err(diagnostic)?;
        let mut groups: Groups<'_> = self
            .keys
            .iter()
            .map(|key| (key.as_str(), Library::default()))
            .collect();
        let mut bindings = BTreeMap::new();
        for row in graph["files"].as_array().unwrap() {
            let Some(key) = row["key"].as_str() else {
                continue;
            };
            let source = row["path"].as_str().unwrap();
            if row["kind"] == "library" {
                bindings.insert(key, source);
            }
            let Some(group) = groups.get_mut(key) else {
                continue;
            };
            let name = row["name"].as_str().unwrap();
            let sha256 = row["sha256"].as_str().unwrap();
            if row["kind"] == "library" {
                group.name = name;
                group.source = source;
                group.sha256 = sha256;
            } else if row["public"] == true {
                group.exports.insert(name, Export { source, sha256 });
            }
        }
        let mut notices = BTreeSet::new();
        let result = match self.action.as_str() {
            "select" => select(bindings, self.toml.as_deref(), self.json)?,
            "list" if self.json => json!(groups),
            "list" => {
                let mut text = String::new();
                for (key, group) in groups {
                    let names = group.exports.keys().copied().collect::<Vec<_>>();
                    writeln!(text, "{key} ({})  {}", group.name, names.join(", ")).unwrap();
                }
                Value::String(text)
            }
            _ => self.elaborate(&files, &selection.bindings, &groups, &mut notices)?,
        };
        for (path, text) in &files {
            if path != PROBE && std::fs::read_to_string(path).as_ref().ok() != Some(text) {
                return Err(failure(
                    "E_CHANGED",
                    format!("{path}: changed during catalog query"),
                ));
            }
        }
        for notice in notices {
            eprintln!("{notice}");
        }
        Ok(result)
    }

    fn elaborate(
        &self,
        files: &libraries::Paths,
        bindings: &libraries::Paths,
        groups: &Groups<'_>,
        notices: &mut BTreeSet<String>,
    ) -> Result<Value, String> {
        let exports: BTreeMap<_, _> = groups
            .iter()
            .flat_map(|(key, group)| {
                group
                    .exports
                    .iter()
                    .map(move |(name, item)| (format!("{key}.{name}"), item))
            })
            .collect();
        if let Some(item) = &self.member {
            if !exports.contains_key(item) {
                return Err(failure(
                    "E_VISIBILITY",
                    format!("{item}: not a public export"),
                ));
            }
        }
        let mut samples: Samples = self
            .samples
            .iter()
            .filter(|(member, _)| {
                let (key, _) = member.rsplit_once('.').unwrap();
                groups.contains_key(key)
            })
            .map(|(member, types)| (member.clone(), types.clone()))
            .collect();
        if let Some(item) = &self.member {
            if let Some(sample) = samples.get_mut(item) {
                sample.retain(|name, _| !self.types.contains_key(name));
            }
        } else if let Some(member) = samples.keys().find(|name| !exports.contains_key(*name)) {
            return Err(catalog_error(format!(
                "{member}: sample does not name a public export"
            )));
        }
        images::distinct(&self.args.images, files.keys()).map_err(|e| failure("E_SIGNATURE", e))?;
        let images = self
            .args
            .images
            .iter()
            .map(|(name, path)| {
                read_source(path)
                    .map(|text| (name.clone(), text))
                    .map_err(|e| failure("E_SIGNATURE", e))
            })
            .collect::<Result<BTreeMap<_, _>, _>>()?;
        let mut project = Project::default();
        let mut checked = BTreeMap::new();
        for (member, entry) in exports {
            if self.member.as_ref().is_some_and(|wanted| wanted != &member) {
                continue;
            }
            let diagnostic = |e: xumi::Error| {
                let file = images::source(&self.args.images, entry.source, &e);
                failure(
                    "E_SIGNATURE",
                    format!(
                        "{member}: {file}:{}:{}: {}: {}",
                        e.at.line, e.at.column, e.code, e.message
                    ),
                )
            };
            let sample = samples.get(&member);
            #[cfg(feature = "named-data")]
            let probe;
            let build = if sample.is_none() && self.types.is_empty() {
                project
                    .build_configured_ref(
                        files,
                        entry.source,
                        &self.args.params,
                        &[],
                        &images,
                        bindings,
                    )
                    .map_err(diagnostic)?
            } else {
                #[cfg(not(feature = "named-data"))]
                return Err(failure("E_SIGNATURE", "type arguments require named-data"));
                #[cfg(feature = "named-data")]
                {
                    let mut words = BTreeMap::new();
                    for (name, text) in sample.into_iter().flatten().chain(&self.types) {
                        let Some(ty) = word(text) else {
                            return Err(failure(
                                "E_SIGNATURE",
                                format!("{member}: invalid type {name}={text}; expected bit, uint[N] or sint[N]"),
                            ));
                        };
                        words.insert(name.clone(), ty);
                    }
                    probe = Project::probe_configured_words(
                        files,
                        entry.source,
                        &self.args.params,
                        &images,
                        bindings,
                        &words,
                    )
                    .map_err(diagnostic)?;
                    &probe
                }
            };
            notices.extend(build.notices().iter().map(ToString::to_string));
            if self.member.is_some() {
                let signature = build.signature();
                let sample = sample.filter(|s| !s.is_empty());
                return Ok(if self.json {
                    let mut result =
                        json!({"member":member,"sha256":entry.sha256,"signature":signature});
                    if let Some(types) = sample {
                        result["sample"] = json!(types);
                    }
                    result
                } else {
                    Value::String(describe(&member, entry, &signature, sample, &self.types))
                });
            }
            checked.insert(member, entry.sha256);
        }
        // Only real files count, not the in-memory import header.
        let count = files.len() - 1;
        Ok(if self.json {
            let mut result =
                json!({"status":"ok","keys":self.keys,"sources":count,"checked":checked});
            if !samples.is_empty() {
                result["samples"] = json!(samples);
            }
            result
        } else {
            let mut text = format!(
                "Checked {} public signatures in {} libraries ({count} files)\n",
                checked.len(),
                groups.len()
            );
            for (member, types) in samples {
                writeln!(text, "  {member}  sample {}", pairs(&types)).unwrap();
            }
            Value::String(text)
        })
    }
}

fn relative(base: &Path, path: &Path) -> Result<String, String> {
    let prefix = base
        .ancestors()
        .find(|p| path.starts_with(p))
        .ok_or_else(|| failure("E_INPUT", "library and output directory must share a root"))?;
    let mut out = PathBuf::new();
    for _ in base.strip_prefix(prefix).unwrap().components() {
        out.push("..");
    }
    out.push(path.strip_prefix(prefix).unwrap());
    Ok(out
        .to_string_lossy()
        .replace(std::path::MAIN_SEPARATOR, "/"))
}

fn select(
    paths: BTreeMap<&str, &str>,
    directory: Option<&str>,
    machine: bool,
) -> Result<Value, String> {
    let base =
        std::fs::canonicalize(directory.unwrap_or(".")).map_err(|e| failure("E_INPUT", e))?;
    if !base.is_dir() {
        return Err(failure("E_INPUT", "expected an existing output directory"));
    }
    let mut args = vec![];
    if directory.is_some() {
        args.push("[libraries]".to_owned());
    }
    for (key, file) in paths {
        let path = Path::new(file);
        let value = relative(&base, path)?;
        if directory.is_some() {
            if path.canonicalize().map_err(|e| failure("E_INPUT", e))? != path {
                return Err(failure(
                    "E_INPUT",
                    format!("{key}: supply the resolved index path for TOML output"),
                ));
            }
            args.push(format!("{key:?} = {}", json!(value)));
        } else {
            let flag = format!("{key}={value}");
            args.push("--library".to_owned());
            args.push(
                if !machine
                    && !flag
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"_@%+=:,./-".contains(&b))
                {
                    format!("'{}'", flag.replace('\'', "'\"'\"'"))
                } else {
                    flag
                },
            );
        }
    }
    if machine {
        Ok(json!(args))
    } else {
        Ok(Value::String(
            args.join(if directory.is_some() { "\n" } else { " " }) + "\n",
        ))
    }
}

fn describe(
    member: &str,
    entry: &Export<'_>,
    sig: &Value,
    sample: Option<&Types>,
    explicit: &Types,
) -> String {
    let mut text = format!("{member}\n{}\nSHA-256 {}\n", entry.source, entry.sha256);
    if let Some(types) = sample {
        writeln!(text, "  sample {}", pairs(types)).unwrap();
    }
    if !explicit.is_empty() {
        writeln!(text, "  type {}", pairs(explicit)).unwrap();
    }
    let params = sig["parameters"].as_object().unwrap();
    if !params.is_empty() {
        let pairs = params
            .iter()
            .map(|(k, v)| format!("{k}={v}"))
            .collect::<Vec<_>>();
        writeln!(text, "  parameters  {}", pairs.join(", ")).unwrap();
    }
    for row in sig["constraints"].as_array().unwrap() {
        writeln!(text, "  where {}", row["text"].as_str().unwrap()).unwrap();
    }
    for (name, domain) in sig["domains"].as_object().unwrap() {
        let rst = &domain["reset"];
        let reset = if rst.is_null() {
            "none".to_owned()
        } else {
            format!(
                "{} {}({})",
                rst["mode"].as_str().unwrap(),
                if rst["active_high"] == true {
                    "high"
                } else {
                    "low"
                },
                rst["signal"].as_str().unwrap()
            )
        };
        writeln!(
            text,
            "  domain {name} = {}({}) reset {reset}",
            domain["edge"].as_str().unwrap(),
            domain["clock"].as_str().unwrap()
        )
        .unwrap();
    }
    if let Some(latch) = sig["latch"].as_object() {
        writeln!(
            text,
            "  latch {}({})",
            if latch["high"] == true { "high" } else { "low" },
            latch["gate"].as_str().unwrap()
        )
        .unwrap();
    }
    for (side, label) in [("inputs", "in"), ("outputs", "out")] {
        for (name, pin) in sig[side].as_object().unwrap() {
            let tag = pin["domain"]
                .as_str()
                .map(|d| format!(" @{d}"))
                .unwrap_or_default();
            write!(
                text,
                "  {label:3} {name}: {}{tag}  (line {})",
                pin["type"].as_str().unwrap(),
                pin["at"]["line"]
            )
            .unwrap();
            // A physical uint alone cannot distinguish a frame from a
            // transposed frame, or an enum from an unrelated record.
            if let Some(layout) = pin.get("layout") {
                let path = sig["interface_pins"][name]["path"].as_str().unwrap_or(name);
                write!(text, "  {path}: {}", layout["name"].as_str().unwrap()).unwrap();
                if let Some(shape) = layout.get("shape") {
                    let element = layout["element_layout"]["name"]
                        .as_str()
                        .unwrap_or_else(|| layout["element"].as_str().unwrap());
                    write!(text, "{shape}: {element}").unwrap();
                }
            }
            text.push('\n');
        }
    }
    text
}

pub(super) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let action = args.next().ok_or_else(|| catalog_error(HELP))?;
    let mut args = args.peekable();
    if matches!(action.as_str(), "-h" | "--help")
        || matches!(args.peek().map(String::as_str), Some("-h" | "--help"))
    {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let req = Request::parse(action, args)?;
    deliver(req.query()?, None, std::iter::empty())
}
