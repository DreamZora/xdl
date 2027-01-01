//! Resolve an external diagnostic using only verified emitter coordinates.
//! Keep objects separate from instance paths: the same file location may
//! describe many instances of the same specialization.
use super::select::logical;
use crate::{read_source, verify_rtl, DesignArgs};
use serde_json::{json, Value};
use std::process::ExitCode;
use xumi::SavedMap;

const HELP: &str =
    "Usage: xumi wave locate SOURCE.xum [design options] | MANIFEST.toml [--config NAME]
       --map MAP.json --target sv|v|rtlil|gates --rtl FILE --line N [--column N]
       [--instance TOP.PATH] [--no-source-comments] [--sim-rtl]
Lines and byte columns start at one. RTLIL records only lines, not columns.
--instance accepts source indices such as Top.u[1] or the exact mapped name.
A successful query may be unmapped, ambiguous or require an instance path.";

struct Query {
    target: String,
    file: String,
    line: usize,
    column: Option<usize>,
    instance: Option<String>,
}

fn number(flag: &str, value: &str) -> Result<usize, String> {
    value
        .parse()
        .ok()
        .filter(|n| *n > 0)
        .ok_or_else(|| format!("E_LOCATION: expected a positive integer after {flag}"))
}

pub(super) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let source = args.next().ok_or(HELP)?;
    if matches!(source.as_str(), "-h" | "--help") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let mut design = DesignArgs::default();
    let (mut map, mut file, mut target, mut config) = (None, None, None, None);
    let (mut line, mut column, mut instance) = (None, None, None);
    let (mut comments, mut simulation) = (true, false);
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("missing argument after {arg}"))
        };
        match arg.as_str() {
            "--map" if map.is_none() => map = Some(take()?),
            "--rtl" if file.is_none() => file = Some(take()?),
            "--target" if target.is_none() => target = Some(take()?),
            "--config" if config.is_none() => config = Some(take()?),
            "--instance" if instance.is_none() => instance = Some(take()?),
            "--line" if line.is_none() => line = Some(number(&arg, &take()?)?),
            "--column" if column.is_none() => column = Some(number(&arg, &take()?)?),
            "--no-source-comments" if comments => comments = false,
            "--sim-rtl" if !simulation => simulation = true,
            _ if design.option(&arg, take)? => (),
            _ => return Err(format!("unexpected argument {arg}\n{HELP}")),
        }
    }
    let map = map.ok_or(HELP)?;
    let query = Query {
        target: target.ok_or(HELP)?,
        file: file.ok_or(HELP)?,
        line: line.ok_or(HELP)?,
        column,
        instance,
    };
    if !matches!(query.target.as_str(), "sv" | "v" | "rtlil" | "gates") {
        return Err(HELP.into());
    }
    let (files, build, _) = super::snapshot(source, config.as_deref(), design)?;
    let saved = SavedMap::parse(&read_source(&map)?)
        .map_err(|e| format!("{map}: E_STALE_MAP: invalid JSON: {e}"))?;
    let (map, rtl) = saved
        .verify_for_lookup(&build, comments, simulation, &query.target)
        .map_err(|e| files.diagnostic(e))?;
    verify_rtl(&query.target, &query.file, rtl.as_bytes())?;
    let row = rtl
        .lines()
        .nth(query.line - 1)
        .ok_or_else(|| format!("E_LOCATION: line {} outside {}", query.line, query.file))?;
    if query.column.is_some_and(|n| n > row.len()) {
        return Err(format!(
            "E_LOCATION: column outside {}:{}",
            query.file, query.line
        ));
    }
    let report = query.locate(&map)?;
    for notice in build.notices() {
        eprintln!("{notice}");
    }
    crate::deliver(report, None, std::iter::empty())
}

// Walk the authoritative hierarchy even if the optional path index exceeded
// its budget. Never expand an unbounded instance tree just for a query.
fn resolve<'a>(map: &'a Value, path: &str) -> Result<(&'a str, String), String> {
    let mut names = path.split('.');
    let mut symbol = map["top"].as_str().expect("verified map");
    let invalid = || format!("E_INSTANCE: unknown instance {path}");
    if names.next() != Some(symbol) {
        return Err(invalid());
    }
    let mut actual = symbol.to_owned();
    for name in names {
        let calls = &map["definitions"][symbol]["instances"];
        // Match source coordinates against actual bindings, not guesses
        // about the number or ordering of generated instances.
        let binding = if name.contains('[') {
            calls
                .as_object()
                .expect("verified instances")
                .keys()
                .find(|s| logical(s) == name)
                .ok_or_else(invalid)?
                .as_str()
        } else {
            name
        };
        symbol = calls[binding]["definition"].as_str().ok_or_else(invalid)?;
        actual.push('.');
        actual.push_str(binding);
    }
    Ok((symbol, actual))
}

impl Query {
    fn locate(&self, map: &Value) -> Result<Value, String> {
        let target = self.target.as_str();
        let selected = self
            .instance
            .as_deref()
            .map(|path| resolve(map, path))
            .transpose()?;
        let mut report = json!({
            "format":"xumi-wave-location-v1","status":"unmapped","top":map["top"],
            "target":target,"rtl":self.file,"line":self.line,"column":self.column,
            "definition":null,"instances":[],"matches":[],
        });
        // Each definition occupies one disjoint region of the output. A
        // module header selects a region, not an implicit source location.
        let owner = map["definitions"]
            .as_object()
            .expect("verified definitions")
            .iter()
            .filter_map(|(symbol, def)| {
                let line = def[target]["line"].as_u64()?;
                (line <= self.line as u64).then_some((line, symbol.as_str(), def))
            })
            .max_by_key(|item| item.0);
        let Some((_, symbol, def)) = owner else {
            return Ok(report);
        };
        let matches = self.matches(def);
        if matches.is_empty() {
            return Ok(report);
        }
        let paths = if let Some((definition, path)) = &selected {
            if *definition != symbol {
                return Err(format!("E_INSTANCE: {path} does not instantiate {symbol}"));
            }
            Some(vec![path.as_str()])
        } else if map["top"] == symbol {
            Some(vec![symbol])
        } else {
            map["paths"].as_object().map(|paths| {
                paths
                    .iter()
                    .filter_map(|(path, owner)| (owner == symbol).then_some(path.as_str()))
                    .collect()
            })
        };
        report["status"] = match &paths {
            None => "needs_instance",
            Some(paths) if paths.len() == 1 && matches.len() == 1 => "unique",
            Some(_) => "ambiguous",
        }
        .into();
        report["definition"] = symbol.into();
        report["instances"] = json!(paths);
        report["matches"] = Value::Array(matches);
        Ok(report)
    }

    // Traverse only schema-defined location records. A user signal may
    // itself be called "sv", "source", "line" or "drivers".
    fn matches(&self, def: &Value) -> Vec<Value> {
        let target = self.target.as_str();
        let mut hits = Vec::new();
        let mut add = |path: &[&str], source: &Value, loc: &Value| {
            let Some(start) = loc["line"].as_u64() else {
                return;
            };
            let end = loc["end_line"].as_u64().unwrap_or(start);
            if !(start..=end).contains(&(self.line as u64)) {
                return;
            }
            let precision = match (loc["column"].as_u64(), loc["end_column"].as_u64()) {
                (Some(a), Some(b)) => {
                    if self.column.is_some_and(|n| !(a..b).contains(&(n as u64))) {
                        return;
                    }
                    "bytes"
                }
                _ if start != end => "lines",
                _ => "line",
            };
            let mut origin = source.clone();
            origin["file"] = def["source"].clone();
            hits.push(json!({"object":path,"source":origin,"location":loc,"precision":precision}));
        };
        add(&[], &def["at"], &def[target]);
        for group in ["signals", "generated", "instances", "memories"] {
            for (name, item) in def[group].as_object().into_iter().flatten() {
                add(&[group, name], &item["source"], &item[target]);
                let sections: &[&str] = match group {
                    "signals" => &["drivers"],
                    "instances" => &["pins"],
                    "memories" => &["read", "write"],
                    _ => &[],
                };
                for &section in sections {
                    for (key, entry) in item[section].as_object().into_iter().flatten() {
                        add(
                            &[group, name, section, key],
                            &entry["source"],
                            &entry[target],
                        );
                    }
                }
                if group == "memories" && target == "gates" {
                    for (i, word) in item["gates"]["words"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .enumerate()
                    {
                        if word["line"] == self.line {
                            add(
                                &[group, name, "gates", "words", &i.to_string()],
                                &item["source"],
                                word,
                            );
                        }
                    }
                }
            }
        }
        for table in ["cells", "wires"] {
            for (name, row) in def["netlists"][target][table]
                .as_object()
                .into_iter()
                .flatten()
            {
                if row["line"] == self.line {
                    add(
                        &["netlists", target, table, name],
                        &row["source"],
                        &json!({"line":self.line,"name":name}),
                    );
                }
            }
        }
        hits
    }
}
