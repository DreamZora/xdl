//! Bounded source generation. Both front ends publish ordinary Xumi and a v1 map.
mod expr;
mod publish;
mod template;
use super::topology;
use crate::DesignArgs;
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const HELP: &str = "Usage: xumi expand TEMPLATE -o FILE.xum [--root DIR] [--config VALUES.toml] [-P NAME=NUMBER]...
                  [--check] [--compile] [--lib FILE]... [--library KEY=FILE]... [--library-root DIR]...
Generate FILE.xum or FILE.h and a .json source map. --check compares both without writing.
Template values come from a flat TOML table of integers and integer arrays. -P overrides scalars.
--compile or any explicit library checks the generated top before publication.";

const MAX_INPUT: usize = 1 << 20;
pub(super) const MAX_OUTPUT: usize = 4 << 20;
pub(super) const MAX_WORK: usize = 65536;
#[derive(Clone, Serialize, Deserialize, PartialEq)]
#[serde(untagged)]
pub(super) enum Value {
    Scalar(u32),
    Column(Vec<u32>),
}

type Parameters = BTreeMap<String, Value>;

fn configured(path: &Path, overrides: Parameters) -> Result<Parameters, String> {
    let input = Template::read(path, crate::containing_dir(path))?;
    let mut values: Parameters =
        toml::from_str(&input.text).map_err(|e| format!("{}: E_PARAM: {e}", path.display()))?;
    for (key, value) in overrides {
        if matches!(values.get(&key), Some(Value::Column(_))) {
            return Err(format!(
                "E_PARAM: cannot override column {key} with a scalar"
            ));
        }
        values.insert(key, value);
    }
    Ok(values)
}

fn digest(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

pub(super) struct Template {
    pub name: String,
    pub text: String,
    digest: String,
}

impl Template {
    fn read(path: &Path, root: &Path) -> Result<Self, String> {
        let resolve =
            |p: &Path| fs::canonicalize(p).map_err(|e| format!("{}: E_IO: {e}", p.display()));
        let path = resolve(path)?;
        let name = path
            .strip_prefix(resolve(root)?)
            .ok()
            .and_then(Path::to_str)
            .ok_or_else(|| {
                format!(
                    "{}: E_TEMPLATE: expected UTF-8 path under {}",
                    path.display(),
                    root.display()
                )
            })?
            .replace(std::path::MAIN_SEPARATOR, "/");
        if !path.is_file() {
            return Err(format!("{name}: E_TEMPLATE: expected a regular file"));
        }
        let mut data = Vec::new();
        let file = fs::File::open(&path).map_err(|e| format!("{name}: E_IO: {e}"))?;
        file.take(MAX_INPUT as u64 + 1)
            .read_to_end(&mut data)
            .map_err(|e| format!("{name}: E_IO: {e}"))?;
        if data.len() > MAX_INPUT {
            return Err(format!(
                "{name}: E_QUOTA: exceeded {MAX_INPUT} template bytes"
            ));
        }
        let text = std::str::from_utf8(&data)
            .map_err(|e| format!("{name}: E_TEMPLATE: {e}"))?
            .replace("\r\n", "\n");
        for (i, line) in text.split_terminator('\n').enumerate() {
            if i >= 16384 || line.chars().count() > 4096 {
                return Err(format!(
                    "{name}:{}: E_QUOTA: expected <=16384 lines of <=4096 characters",
                    i + 1
                ));
            }
            if line.contains(['\u{85}', '\u{2028}', '\u{2029}'])
                || line.bytes().any(|b| b != b'\t' && b.is_ascii_control())
            {
                return Err(format!(
                    "{name}:{}: E_TEMPLATE: unsupported control character or line break",
                    i + 1
                ));
            }
        }
        Ok(Self {
            name,
            text,
            digest: digest(&data),
        })
    }
}

// Alphabetical field order keeps expand's v1 JSON byte-compatible, including
// when the template is read on one host and verified on another.
#[derive(Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Span {
    #[serde(skip_serializing_if = "Option::is_none")]
    axes: Option<Vec<String>>,
    coordinate: Vec<u32>,
    end: usize,
    line: usize,
    role: String,
    start: usize,
    template: String,
}

#[derive(Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Map {
    file: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    generator: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    parameters: Option<Parameters>,
    sha256: String,
    spans: Vec<Span>,
    templates: BTreeMap<String, String>,
    version: u32,
}

pub(super) struct Generated {
    text: String,
    map: Map,
}

impl Generated {
    pub fn new(input: &Template, parameters: Option<Parameters>) -> Self {
        Self {
            text: String::new(),
            map: Map {
                file: String::new(),
                generator: parameters.is_none().then(|| "topology".into()),
                parameters,
                sha256: String::new(),
                spans: Vec::new(),
                templates: BTreeMap::from([(input.name.clone(), input.digest.clone())]),
                version: 1,
            },
        }
    }

    pub fn emit(
        &mut self,
        line: usize,
        role: String,
        axes: Option<Vec<String>>,
        coordinate: Vec<u32>,
        text: &str,
    ) -> Result<(), String> {
        let start = self.map.spans.last().map_or(1, |s| s.end + 1);
        let end = start - 1 + text.lines().count();
        if end < start || role.trim().is_empty() {
            return Err("E_ORIGIN: expected Xumi text and origin role".into());
        }
        if end > MAX_WORK
            || self.text.len() + text.len() + usize::from(!text.ends_with('\n')) > MAX_OUTPUT
        {
            return Err(format!(
                "E_QUOTA: exceeded {MAX_WORK} lines or {MAX_OUTPUT} output bytes"
            ));
        }
        self.text.push_str(text);
        if !text.ends_with('\n') {
            self.text.push('\n');
        }
        self.map.spans.push(Span {
            axes,
            coordinate,
            end,
            line,
            role,
            start,
            template: self.map.templates.first_key_value().unwrap().0.clone(),
        });
        Ok(())
    }

    fn render(input: &Template, file: &str, params: Option<&Parameters>) -> Result<Self, String> {
        if let Some(params) = params {
            for (name, value) in params {
                let Value::Scalar(n) = value else { continue };
                if *n > i32::MAX as u32 {
                    return Err(format!(
                        "{}: E_STATIC: invalid parameter {name}={n}",
                        input.name
                    ));
                }
            }
        }
        let mut out = match params {
            Some(values) => template::render(input, values)?,
            None => topology::render(input)?,
        };
        out.map.file = file.to_owned();
        out.map.sha256 = digest(out.text.as_bytes());
        Ok(out)
    }
}

fn sidecar(path: &Path) -> PathBuf {
    let mut name = path.as_os_str().to_os_string();
    name.push(".json");
    PathBuf::from(name)
}

pub(super) fn locate(path: &Path, line: usize, root: &Path) -> Result<ExitCode, String> {
    let stale = |e: &str| format!("{}: E_STALE: {e}", path.display());
    let bytes = fs::read(sidecar(path)).map_err(|e| stale(&e.to_string()))?;
    let report: Map = serde_json::from_slice(&bytes)
        .map_err(|e| format!("{}: E_ORIGIN: unsupported source map: {e}", path.display()))?;
    if report.version != 1
        || path.file_name() != Some(report.file.as_ref())
        || digest(&fs::read(path).map_err(|e| stale(&e.to_string()))?) != report.sha256
    {
        return Err(stale("generated file changed"));
    }
    let mut matches = report
        .spans
        .iter()
        .filter(|span| span.start <= line && line <= span.end);
    let site = matches
        .next()
        .filter(|s| s.start > 0 && s.line > 0 && matches.next().is_none())
        .ok_or_else(|| format!("{}:{line}: E_ORIGIN: expected one origin", path.display()))?;
    let key = &site.template;
    let source = root.join(key);
    let changed = || stale(&format!("template {key} changed"));
    let expected = report.templates.get(key).ok_or_else(changed)?;
    if report.parameters.is_some() || report.generator.is_some() || site.axes.is_some() {
        // Recompute the coordinates too. Matching the two input hashes alone
        // cannot tell whether a sidecar's row or column has been edited.
        let input = Template::read(&source, root).map_err(|_| changed())?;
        if input.name != *key || input.digest != *expected {
            return Err(changed());
        }
        let current = Generated::render(&input, &report.file, report.parameters.as_ref())
            .map_err(|e| stale(&e))?;
        if current.map != report {
            return Err(stale("source map differs from regeneration"));
        }
    } else {
        // Legacy Source.emit maps reference call sites, not executable inputs.
        let resolved = fs::canonicalize(source).map_err(|_| changed())?;
        if !resolved.starts_with(fs::canonicalize(root).map_err(|_| changed())?)
            || !resolved.is_file()
            || digest(&fs::read(&resolved).map_err(|_| changed())?) != *expected
        {
            return Err(changed());
        }
    }
    crate::deliver(json!(site), None, std::iter::empty())
}

pub(super) fn generate(
    mut args: impl Iterator<Item = String>,
    plan: bool,
) -> Result<ExitCode, String> {
    let mut input = None;
    let mut output = None;
    let mut root = PathBuf::from(".");
    let mut params = Parameters::new();
    let mut config = None;
    let mut check = false;
    let mut compile = false;
    let mut design = DesignArgs::default();
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("missing argument after {arg}"))
        };
        match arg.as_str() {
            "--help" | "-h" => {
                println!("{}", if plan { topology::HELP } else { HELP });
                return Ok(ExitCode::SUCCESS);
            }
            "-o" | "--output" if output.is_none() => output = Some(PathBuf::from(take()?)),
            "--root" => root = take()?.into(),
            "--config" if !plan && config.is_none() => config = Some(PathBuf::from(take()?)),
            "--check" => check = true,
            "--compile" => compile = true,
            "--lib" | "--library" | "--library-root" => {
                design.option(&arg, take)?;
                compile = true;
            }
            "-P" if !plan => {
                let item = take()?;
                let (name, value) = item
                    .split_once('=')
                    .ok_or("E_PARAM: expected NAME=NUMBER")?;
                if !expr::name(name)
                    || params
                        .insert(name.to_owned(), Value::Scalar(expr::decimal(value)?))
                        .is_some()
                {
                    return Err(format!(
                        "E_PARAM: expected a unique NAME=NUMBER, got {item:?}"
                    ));
                }
            }
            _ if !arg.starts_with('-') && input.is_none() => input = Some(PathBuf::from(arg)),
            _ => return Err(format!("unexpected argument {arg}")),
        }
    }
    let path = input.ok_or("E_TEMPLATE: missing input file")?;
    let dest = output.ok_or("E_OUTPUT: missing -o FILE.xum")?;
    match dest.extension().and_then(|s| s.to_str()) {
        Some("xum") => (),
        Some("h") if !plan && !compile => (),
        _ => return Err("E_OUTPUT: expected .xum (or .h for expand without compilation)".into()),
    }
    if let Some(path) = config {
        params = configured(&path, params)?;
    }
    let file = dest.file_name().unwrap().to_str().unwrap();
    let input = Template::read(&path, &root)?;
    let generated = Generated::render(&input, file, (!plan).then_some(&params))?;
    generated.publish(&path, &dest, check, compile.then_some(design))?;
    let receipt = json!({"file":dest,"checked":check,"compiled":compile,
        "lines":generated.map.spans.last().unwrap().end,"parameters":generated.map.parameters});
    crate::deliver(receipt, None, std::iter::empty())
}

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    generate(args, false)
}
