//! A target describes supported shapes and names of Yosys passes and cells.
//! Profiles cannot supply commands, paths to scripts, or output filenames.
use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Profile {
    version: u32,
    pub target: String,
    synth: String,
    options: Vec<String>,
    pub capabilities: BTreeMap<String, Capability>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Capability {
    pub cell: String,
    pub output: String,
    pub bank_suffix: Option<String>,
    pub modes: Vec<String>,
    pub shapes: Vec<[usize; 2]>,
    pub sign_parameters: Option<[String; 2]>,
    pub parameters: Option<BTreeMap<String, usize>>,
    options: Vec<String>,
    lowering: Option<Lowering>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Lowering {
    before: String,
    maps: Vec<String>,
    defines: Vec<String>,
}

fn token(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

pub(super) fn identifier(s: &str) -> bool {
    token(s) && !s.as_bytes()[0].is_ascii_digit()
}

impl Lowering {
    fn valid(&self) -> bool {
        identifier(&self.before)
            && !self.maps.is_empty()
            && self.maps.iter().all(|name| {
                name.strip_prefix("+/")
                    .and_then(|s| s.strip_suffix(".v"))
                    .is_some_and(|s| s.split('/').all(token))
            })
            && self.defines.iter().all(|arg| {
                arg.split_once('=').is_some_and(|(key, value)| {
                    identifier(key) && token(value.strip_prefix('$').unwrap_or(value))
                })
            })
    }
}

impl Capability {
    fn validate(&self, key: &str, version: u32) -> Result<(), String> {
        let allowed: &[&str] = match (key, &self.sign_parameters) {
            ("product", Some([a, b])) if identifier(a) && identifier(b) && a != b => {
                &["umul", "smul"]
            }
            ("ram", None) => &["read_old", "read_new", "read_disjoint"],
            _ => return Err(format!("invalid capability or sign parameters: {key}")),
        };
        if let Some(suffix) = &self.bank_suffix {
            if version < 2
                || key != "ram"
                || !suffix
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"._".contains(&b))
            {
                return Err(format!("invalid {key} bank_suffix"));
            }
        }
        if !identifier(&self.cell)
            || !identifier(&self.output)
            || self.modes.is_empty()
            || self.modes.iter().any(|m| !allowed.contains(&m.as_str()))
            || self.shapes.is_empty()
            || self.shapes.iter().any(|s| s.contains(&0))
        {
            return Err(format!("invalid {key} cell, output, modes or shapes"));
        }
        for option in &self.options {
            let valid = option.strip_prefix('-').is_some_and(|s| {
                token(s)
                    && s.as_bytes()[0].is_ascii_lowercase()
                    && !s.bytes().any(|b| b.is_ascii_uppercase())
            });
            if !valid
                || matches!(
                    option.as_str(),
                    "-top" | "-device" | "-run" | "-json" | "-blif" | "-edif"
                )
            {
                return Err(format!("invalid {key} option {option:?}"));
            }
        }
        if (version == 1 && (self.parameters.is_some() || self.lowering.is_some()))
            || self
                .parameters
                .as_ref()
                .is_some_and(|p| p.keys().any(|k| !identifier(k)))
            || self.lowering.as_ref().is_some_and(|l| !l.valid())
        {
            return Err(format!("invalid {key} lowering or parameter constraints"));
        }
        Ok(())
    }
}

impl Profile {
    pub fn parse(raw: &[u8], required: &BTreeSet<String>) -> Result<Self, String> {
        let text = std::str::from_utf8(raw).map_err(|e| e.to_string())?;
        let mut profile: Profile = toml::from_str(text).map_err(|e| e.to_string())?;
        if !matches!(profile.version, 1 | 2)
            || profile.target.is_empty()
            || !profile
                .target
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
            || !profile.synth.strip_prefix("synth_").is_some_and(token)
            || !matches!(profile.options.as_slice(), [] | [_, _])
            || matches!(profile.options.as_slice(), [k,v] if k != "-device" || !token(v))
        {
            return Err("invalid target version, name, synthesis pass or options".into());
        }
        let mut names = BTreeSet::new();
        for (key, cap) in &profile.capabilities {
            cap.validate(key, profile.version)?;
            if !names.insert(&cap.cell) {
                return Err(format!("duplicate cell {}", cap.cell));
            }
        }
        for key in required {
            if !profile.capabilities.contains_key(key) {
                return Err(format!("{} lacks capability {key}", profile.target));
            }
        }
        profile.capabilities.retain(|key, _| required.contains(key));
        Ok(profile)
    }

    pub fn script(&self, top: &str) -> Result<String, String> {
        let mut base = format!("{} -top {top}", self.synth);
        let mut lowering = None;
        for option in &self.options {
            base.push(' ');
            base.push_str(option);
        }
        for cap in self.capabilities.values() {
            for option in &cap.options {
                base.push(' ');
                base.push_str(option);
            }
            if let Some(custom) = &cap.lowering {
                if lowering.replace(custom).is_some() {
                    return Err("multiple lowering points requested".into());
                }
            }
        }
        // A custom lowering inserts one techmap pass between two stages of
        // the selected synthesis flow, using only Yosys-installed maps.
        let synth = match lowering {
            None => base,
            Some(l) => {
                let label = &l.before;
                let mut map = String::from("techmap");
                for name in &l.maps {
                    map.push_str(&format!(" -map {name}"));
                }
                for arg in &l.defines {
                    map.push_str(&format!(" -D {arg}"));
                }
                format!("{base} -run begin:{label}; {map}; {base} -run {label}:")
            }
        };
        Ok(format!(
            "read_rtlil design.il; hierarchy -check -top {top}; flatten; check -assert; \
             write_json raw.json; {synth}; check -assert; scc -expect 0; \
             write_json mapped.json; write_verilog -noattr mapped.v"
        ))
    }
}
