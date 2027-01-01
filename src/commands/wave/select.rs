//! Resolve selectors in the source hierarchy before binding flattened slots.
//! A scalar selection is relative to the current object, never a raw slot ID.
use serde::Serialize;
use serde_json::{json, Value};
use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet};
use xumi::ir::{Design, Role, Signal, Type};
use xumi::project::Build;

#[derive(Serialize)]
pub(super) struct Probe {
    pub path: String,
    pub id: String,
    pub instance: String,
    pub definition: String,
    pub source: Value,
    pub domain: Option<String>,
    pub signal: String,
    pub lsb: usize,
    pub msb: usize,
    pub width: usize,
    #[serde(skip)]
    pub index: usize,
}

fn index(raw: &str) -> Option<usize> {
    if !raw.is_empty() && raw.bytes().all(|c| c.is_ascii_digit()) {
        raw.parse().ok()
    } else {
        None
    }
}

fn bracket(text: &str) -> Option<(&str, &str)> {
    text.strip_prefix('[')?.split_once(']')
}

// Only a final selector can be a bit slice. Unsubscripted composites can
// also be sampled as their full packed value.
fn select(d: &Design, pin: &Signal, suffix: &str) -> Option<(usize, usize)> {
    #[cfg(feature = "named-data")]
    let (low, width, suffix) = {
        use xumi::ir::LayoutBody;
        let mut low = 0;
        let mut width = pin.ty.width();
        let mut suffix = suffix;
        let mut selected = d.layouts.get(&pin.name);
        while let Some(layout) = selected {
            if suffix.is_empty() {
                break;
            }
            match &layout.body {
                LayoutBody::Parameter(actual) => selected = Some(actual),
                LayoutBody::Struct(fields) if suffix.starts_with('.') => {
                    let rest = &suffix[1..];
                    let end = rest.find(['.', '[']).unwrap_or(rest.len());
                    let field = fields.iter().find(|field| field.name == rest[..end])?;
                    low += field.low;
                    width = field.ty.width();
                    selected = field.nested.as_ref();
                    suffix = &rest[end..];
                }
                LayoutBody::Array {
                    shape,
                    element,
                    nested,
                } => {
                    if bracket(suffix)?.0.contains(':') {
                        break;
                    }
                    let mut offset = 0;
                    for &size in shape {
                        let (raw, rest) = bracket(suffix)?;
                        let n = index(raw).filter(|&n| n < size)?;
                        offset = offset * size + n;
                        suffix = rest;
                    }
                    width = element.width();
                    low += offset * width;
                    selected = nested.as_ref();
                }
                _ => break,
            }
        }
        (low, width, suffix)
    };
    #[cfg(not(feature = "named-data"))]
    let (low, width) = {
        let _ = d;
        (0, pin.ty.width())
    };

    if suffix.is_empty() {
        return Some((low, width));
    }
    let (raw, rest) = bracket(suffix)?;
    let (msb, lsb) = raw.split_once(':').unwrap_or((raw, raw));
    let (hi, lo) = (index(msb)?, index(lsb)?);
    (rest.is_empty() && lo <= hi && hi < width).then(|| (low + lo, hi - lo + 1))
}

fn spelling<'a>(d: &'a Design, pin: &'a Signal) -> &'a str {
    #[cfg(feature = "interfaces")]
    if let Some(field) = d.interface_pins.get(&pin.name) {
        return &field.path;
    }
    let _ = d;
    &pin.name
}

// Only rewrite a binding that actually exists in this specialization.
// User selectors with brackets may instead be packed fields or bit ranges.
pub(super) fn logical(name: &str) -> Cow<'_, str> {
    match name.split_once("$gen$") {
        Some((base, indices)) => Cow::Owned(format!("{base}[{}]", indices.replace('$', "]["))),
        None => Cow::Borrowed(name),
    }
}

fn match_pin<'a>(d: &'a Design, tail: &str) -> Option<(&'a Signal, usize)> {
    d.signals
        .iter()
        .filter(|pin| !matches!(pin.role, Role::InstanceOutput))
        .filter_map(|pin| {
            let generated = logical(&pin.name);
            for name in [spelling(d, pin), pin.name.as_str(), generated.as_ref()] {
                if tail
                    .strip_prefix(name)
                    .is_some_and(|s| s.is_empty() || s.starts_with(['.', '[']))
                {
                    return Some((pin, name.len()));
                }
            }
            None
        })
        .max_by_key(|(_, len)| *len)
}

fn resolve(
    build: &Build,
    flat: &Design,
    slots: &BTreeMap<&str, usize>,
    path: &str,
) -> Option<Probe> {
    let mut tail = path.strip_prefix(&build.top)?.strip_prefix('.')?;
    let mut definition = build.top.as_str();
    let mut d = &build.root().design;
    let mut calls = Vec::new();
    while let Some((name, rest)) = tail.split_once('.') {
        let Some(call) = d
            .instances
            .iter()
            .find(|c| c.name == name || logical(&c.name) == name)
        else {
            break;
        };
        calls.push(call);
        definition = &call.definition;
        d = &build.definitions[definition].design;
        tail = rest;
    }
    let instance = &path[..path.len() - tail.len() - 1];
    let (pin, end) = match_pin(d, tail)?;
    let (lsb, width) = select(d, pin, &tail[end..])?;

    // Control pins are wired to ancestor pins and are not duplicated
    // in the flattened model. Keep the actual child declaration for lookup.
    let mut name = pin.name.as_str();
    while let Some(parent) = calls.last().copied().and_then(|c| c.controls.get(name)) {
        name = parent;
        calls.pop();
    }
    let mut signal = String::new();
    for c in calls {
        signal.push_str(&c.name);
        signal.push('.');
    }
    signal.push_str(name);
    let &index = slots.get(signal.as_str())?;
    let mut source = json!(pin.at);
    source["file"] = json!(d.source);
    Some(Probe {
        path: path.into(),
        id: String::new(),
        instance: instance.into(),
        definition: definition.into(),
        source,
        domain: flat.signals[index].domain.clone(),
        signal: format!("{}.{}", build.top, signal),
        lsb,
        msb: lsb + width - 1,
        width,
        index,
    })
}

pub(super) fn probes(
    build: &Build,
    flat: &Design,
    events: bool,
    mut paths: Vec<String>,
) -> Result<Vec<Probe>, String> {
    if paths.is_empty() {
        let d = &build.root().design;
        paths.extend(
            d.signals
                .iter()
                .filter(|s| {
                    matches!(s.role, Role::Input | Role::Output { .. })
                        && (events || s.ty != Type::Clock)
                })
                .map(|s| format!("{}.{}", build.top, spelling(d, s))),
        );
    }
    if paths.is_empty() {
        return Err("E_PROBE: no observable ports; select a signal with --probe".into());
    }
    let slots: BTreeMap<_, _> = flat
        .signals
        .iter()
        .enumerate()
        .map(|(n, s)| (s.name.as_str(), n))
        .collect();
    let mut unique = BTreeSet::new();
    let mut result = Vec::with_capacity(paths.len());
    for name in paths {
        let path = if name.contains('.') {
            name
        } else {
            format!("{}.{name}", build.top)
        };
        let mut probe = resolve(build, flat, &slots, &path)
            .ok_or_else(|| format!("E_PROBE: unknown signal, field or invalid range {path}"))?;
        if !events && flat.signals[probe.index].ty == Type::Clock {
            return Err(format!(
                "E_PROBE: implicit clock {path} has no measured level; use --events"
            ));
        }
        if !unique.insert(path.clone()) {
            return Err(format!("E_PROBE: duplicate probe {path}"));
        }
        probe.id = format!("v{}", result.len());
        result.push(probe);
    }
    Ok(result)
}
