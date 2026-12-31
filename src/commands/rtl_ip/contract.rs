//! Only verified integer values and identifiers may enter generated HDL or Yosys.
use super::{Args, Params, Port, Ports};
use serde::Deserialize;
use std::collections::BTreeMap;
use std::path::Path;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Contract {
    version: u32,
    pub module: String,
    pub rtl: Vec<String>,
    #[serde(default)]
    pub pins: BTreeMap<String, String>,
    pub parameters: Option<BTreeMap<String, String>>,
    pub ports: Option<Ports>,
    pub clock: Option<String>,
    pub reset: Option<String>,
}

pub(super) fn identifier(name: &str) -> Result<(), String> {
    if name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && name.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
    {
        Ok(())
    } else {
        Err(format!("E_NAME: unsupported RTL identifier {name:?}"))
    }
}

impl Contract {
    pub fn load(args: &Args, contents: Option<&str>) -> Result<Self, String> {
        let cfg = if let (Some(path), Some(text)) = (&args.manifest, contents) {
            if args.module.is_some() || !args.rtl.is_empty() {
                return Err("E_MANIFEST: use either --manifest or --module with --rtl".into());
            }
            let mut cfg: Self =
                toml::from_str(text).map_err(|e| format!("{path}: E_MANIFEST: {e}"))?;
            for name in &mut cfg.rtl {
                let base = crate::containing_dir(Path::new(path));
                *name = base.join(&*name).to_string_lossy().into_owned();
            }
            cfg
        } else {
            Self {
                version: 1,
                module: args.module.clone().ok_or("E_MANIFEST: expected --module")?,
                rtl: args.rtl.clone(),
                pins: BTreeMap::new(),
                parameters: None,
                ports: None,
                clock: None,
                reset: None,
            }
        };
        if cfg.version != 1 || cfg.rtl.is_empty() {
            return Err("E_MANIFEST: expected version 1 and one or more explicit RTL files".into());
        }
        identifier(&cfg.module)?;
        for key in cfg.pins.keys().chain(cfg.pins.values()) {
            identifier(key)?;
        }
        if args.source.is_none() && !cfg.pins.is_empty() {
            return Err("E_PORT: logical pin mapping requires a Xumi model".into());
        }
        if cfg.clock.is_some() != cfg.reset.is_some() {
            return Err("E_MODEL: specify clock and reset together".into());
        }
        Ok(cfg)
    }

    pub fn pin<'a>(&'a self, name: &'a str) -> &'a str {
        self.pins.get(name).map_or(name, String::as_str)
    }

    pub fn check_ports(&self, ports: &Ports) -> Result<(), String> {
        if let Some(expected) = &self.ports {
            if expected != ports {
                return Err(format!(
                    "E_PORT: {} expected {expected:?}, got {ports:?}",
                    self.module
                ));
            }
        }
        if let (Some(clk), Some(rst)) = (&self.clock, &self.reset) {
            let control = Port {
                direction: "input".into(),
                width: 1,
                signed: false,
            };
            if clk == rst || ports.get(clk) != Some(&control) || ports.get(rst) != Some(&control) {
                return Err(format!(
                    "E_PORT: expected distinct one-bit inputs for clock={clk}, reset={rst}"
                ));
            }
        }
        Ok(())
    }

    pub fn resolve(&self, local: &Params) -> Result<Params, String> {
        let Some(expressions) = &self.parameters else {
            return Ok(local.clone());
        };
        expressions
            .iter()
            .map(|(name, text)| {
                identifier(name)?;
                let mut input = text.as_str();
                let value = expression(&mut input, local, 0, 0)
                    .and_then(|n| {
                        if !input.trim().is_empty() {
                            Err("unexpected token".into())
                        } else {
                            Ok(n)
                        }
                    })
                    .map_err(|e| {
                        format!(
                            "E_PARAM: {}.{name} = {text:?} with {local:?}: {e}",
                            self.module
                        )
                    })?;
                Ok((name.clone(), value))
            })
            .collect()
    }
}

// Contract expressions have no calls, strings or implicit inputs. Like Xumi,
// '/' means exact division; every intermediate must be a nonnegative i32.
fn expression(input: &mut &str, local: &Params, minimum: u8, depth: u8) -> Result<i32, String> {
    if depth >= 64 {
        return Err("expression too deep".into());
    }
    *input = input.trim_start();
    let mut left = if let Some(rest) = input.strip_prefix('(') {
        *input = rest;
        let n = expression(input, local, 0, depth + 1)?;
        *input = input.trim_start().strip_prefix(')').ok_or("missing ')'")?;
        n
    } else {
        let len = input
            .bytes()
            .take_while(|b| b.is_ascii_alphanumeric() || *b == b'_')
            .count();
        let (term, rest) = input.split_at(len);
        *input = rest;
        if term.is_empty() {
            return Err("expected integer or parameter".into());
        }
        if term.bytes().all(|b| b.is_ascii_digit()) {
            term.parse::<i32>().map_err(|e| e.to_string())?
        } else {
            *local
                .get(term)
                .ok_or_else(|| format!("unknown parameter {term}"))?
        }
    };
    loop {
        *input = input.trim_start();
        let op = input.as_bytes().first().copied();
        let power = match op {
            Some(b'+' | b'-') => 1,
            Some(b'*' | b'/') => 2,
            _ => break,
        };
        if power < minimum {
            break;
        }
        *input = &input[1..];
        let right = expression(input, local, power + 1, depth + 1)?;
        left = match op {
            Some(b'+') => left.checked_add(right),
            Some(b'-') => left.checked_sub(right).filter(|n| *n >= 0),
            Some(b'*') => left.checked_mul(right),
            _ if right > 0 && left % right == 0 => Some(left / right),
            _ => return Err("expected exact division by a positive integer".into()),
        }
        .ok_or("outside 0..2147483647")?;
    }
    Ok(left)
}
