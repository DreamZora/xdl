//! Generate ordinary Xumi and its line map from an explicit, finite code table.
use super::digest;
use serde::de::{Deserializer, IgnoredAny, MapAccess, Visitor};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::fmt::{self, Write as _};
use std::fs::{self, File};
use std::io::Read;
use std::process::ExitCode;

const HELP: &str = "Usage: xumi enums SPEC.json [--compact] [--map | --check Xumi MAP]
Emit a decoder or its line map, or verify both files byte for byte.
--compact folds equivalent cases for known input codes.";
const MAX_SPEC: u64 = 65536;

enum Mode {
    Source,
    Map,
    Check(String, String),
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut spec = None;
    let mut compact = false;
    let mut mode = Mode::Source;
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--help" | "-h" => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--compact" => compact = true,
            "--map" if matches!(mode, Mode::Source) => mode = Mode::Map,
            "--check" if matches!(mode, Mode::Source) => {
                mode = Mode::Check(args.next().ok_or(HELP)?, args.next().ok_or(HELP)?)
            }
            _ if spec.is_none() && !arg.starts_with('-') => spec = Some(arg),
            _ => return Err(format!("unexpected argument {arg}\n{HELP}")),
        }
    }
    let path = spec.ok_or(HELP)?;
    let product = generate(&path, compact, mode).map_err(|err| format!("{path}: {err}"))?;
    match product {
        Some(text) => crate::deliver(Value::String(text), None, std::iter::empty()),
        None => Ok(ExitCode::SUCCESS),
    }
}

// The v1 map records declaration order for passthrough members. Value orders
// object keys lexically, so obtain the order directly from the validated text.
#[derive(Deserialize)]
struct Order {
    #[serde(deserialize_with = "ordered_names")]
    members: Vec<String>,
}

fn ordered_names<'de, D: Deserializer<'de>>(input: D) -> Result<Vec<String>, D::Error> {
    struct Names;
    impl<'de> Visitor<'de> for Names {
        type Value = Vec<String>;
        fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
            f.write_str("the members object")
        }
        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
            let mut keys = Vec::new();
            while let Some((key, _)) = map.next_entry::<String, IgnoredAny>()? {
                keys.push(key);
            }
            Ok(keys)
        }
    }
    input.deserialize_map(Names)
}

fn fields(obj: &Value, path: &str, names: &[&str]) -> Result<(), String> {
    if obj.as_object().is_some_and(|map| {
        map.len() == names.len() && names.iter().all(|key| map.contains_key(*key))
    }) {
        Ok(())
    } else {
        Err(format!("E_SHAPE #{path}: expected exactly {names:?}"))
    }
}

fn name<'a>(value: Option<&'a str>, path: &str) -> Result<&'a str, String> {
    value
        .filter(|s| {
            s.len() <= 48
                && s.as_bytes().first().is_some_and(u8::is_ascii_uppercase)
                && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
        })
        .ok_or_else(|| {
            format!("E_NAME #{path}: expected an ASCII name starting in A-Z, up to 48 characters")
        })
}

fn integer(value: &Value, path: &str, low: u64, high: u64) -> Result<u64, String> {
    value
        .as_u64()
        .filter(|n| (low..=high).contains(n))
        .ok_or_else(|| format!("E_RANGE #{path}: expected an integer in [{low}, {high}]"))
}

struct Arm<'a> {
    labels: Vec<&'a str>,
    value: u64,
}

struct Decoder<'a> {
    module: &'a str,
    width: u64,
    result_width: u64,
    order: Vec<String>,
    codes: BTreeMap<u64, &'a str>,
    arms: Vec<Arm<'a>>,
    owners: BTreeMap<&'a str, usize>,
    fallback: u64,
    origins: Vec<String>,
}

impl<'a> Decoder<'a> {
    fn parse(spec: &'a Value, raw: &str) -> Result<Self, String> {
        fields(
            spec,
            "",
            &[
                "version",
                "module",
                "width",
                "result_width",
                "members",
                "arms",
                "invalid",
            ],
        )?;
        integer(&spec["version"], "/version", 1, 1)?;
        let module = name(spec["module"].as_str(), "/module")?;
        let width = integer(&spec["width"], "/width", 1, 64)?;
        let result_width = integer(&spec["result_width"], "/result_width", 1, 64)?;
        let max_code = u64::MAX >> (64 - width);
        let max_result = u64::MAX >> (64 - result_width);

        let members = spec["members"]
            .as_object()
            .filter(|m| (1..=64).contains(&m.len()))
            .ok_or("E_SHAPE #/members: expected 1 to 64 named members")?;
        let order = serde_json::from_str::<Order>(raw)
            .map_err(|e| format!("E_JSON #: {e}"))?
            .members;
        let mut codes = BTreeMap::new();
        for key in &order {
            let (label, number) = members.get_key_value(key).expect("same members object");
            let label = name(Some(label), "/members")?;
            let path = format!("/members/{label}");
            let code = integer(number, &path, 0, max_code)?;
            if let Some(first) = codes.insert(code, label) {
                return Err(format!(
                    "E_ENCODING #{path}: code {code} already used by {first}"
                ));
            }
        }

        let mut owners = BTreeMap::new();
        let mut arms = Vec::new();
        let rows = spec["arms"]
            .as_array()
            .ok_or("E_SHAPE #/arms: expected an array")?;
        for (index, row) in rows.iter().enumerate() {
            let at = format!("/arms/{index}");
            fields(row, &at, &["when", "value"])?;
            let value = integer(&row["value"], &format!("{at}/value"), 0, max_result)?;
            let when = row["when"]
                .as_array()
                .filter(|v| !v.is_empty())
                .ok_or_else(|| format!("E_SHAPE #{at}/when: expected nonempty array"))?;
            let mut labels = Vec::new();
            for (pos, item) in when.iter().enumerate() {
                let path = format!("{at}/when/{pos}");
                let label = name(item.as_str(), &path)?;
                if !members.contains_key(label) {
                    return Err(format!("E_MEMBER #{path}: undeclared member {label}"));
                }
                if let Some(first) = owners.insert(label, index) {
                    return Err(format!(
                        "E_OVERLAP #{path}: {label} already covered in /arms/{first}"
                    ));
                }
                labels.push(label);
            }
            arms.push(Arm { labels, value });
        }
        let missing: Vec<_> = members
            .keys()
            .map(String::as_str)
            .filter(|n| !owners.contains_key(n))
            .collect();
        if !missing.is_empty() {
            return Err(format!(
                "E_MISSING #/arms: uncovered members {}",
                missing.join(", ")
            ));
        }

        let policy = &spec["invalid"];
        let (fallback, origins) = if policy
            .as_object()
            .is_some_and(|p| p.len() == 1 && p.contains_key("as"))
        {
            let label = name(policy["as"].as_str(), "/invalid/as")?;
            let index = *owners
                .get(label)
                .ok_or_else(|| format!("E_MEMBER #/invalid/as: undeclared fallback {label}"))?;
            (
                arms[index].value,
                vec!["/invalid/as".into(), format!("/arms/{index}/value")],
            )
        } else {
            fields(policy, "/invalid", &["value"])?;
            (
                integer(&policy["value"], "/invalid/value", 0, max_result)?,
                vec!["/invalid/value".into()],
            )
        };
        Ok(Self {
            module,
            width,
            result_width,
            order,
            codes,
            arms,
            owners,
            fallback,
            origins,
        })
    }

    fn render(self, compact: bool) -> (String, BTreeMap<usize, Vec<String>>) {
        let mut source = String::new();
        let mut lines = BTreeMap::new();
        let mut emit = |line: String, paths: Vec<String>| {
            writeln!(source, "{line}").unwrap();
            lines.insert(lines.len() + 1, paths);
        };

        let Self {
            module,
            width,
            result_width,
            order,
            codes,
            arms,
            owners,
            fallback,
            mut origins,
        } = self;
        emit(
            format!(
                "module {module}(in code: uint[{width}], out value: uint[{result_width}], out invalid: bit) {{"
            ),
            vec!["/module".into(), "/width".into(), "/result_width".into()],
        );
        let result = |label: &str| arms[owners[label]].value;
        let passthrough = compact
            && width == result_width
            && codes.iter().all(|(&code, label)| code == result(label));
        // A dense table has fewer than 128 physical codes. Never shift a u64
        // by 64 or enumerate the domain of a sparse declaration.
        let dense = compact && (1u128 << width) < 2 * codes.len() as u128;
        let mut hits = Vec::new();
        for (&code, label) in &codes {
            if dense && (passthrough || result(label) == fallback) {
                continue;
            }
            hits.push(format!("hit_{label}"));
            emit(
                format!("    let hit_{label} = code == {code}"),
                vec![format!("/members/{label}")],
            );
        }
        let bad = if dense {
            (0..(1u64 << width))
                .filter(|v| !codes.contains_key(v))
                .map(|v| format!("(code == {v})"))
                .collect::<Vec<_>>()
                .join(" | ")
        } else {
            format!("!({})", hits.join(" | "))
        };
        let invalid = if bad.is_empty() { "0" } else { &bad };
        emit(
            format!("    drive invalid = {invalid}"),
            vec!["/members".into()],
        );

        if passthrough {
            origins.extend((0..arms.len()).map(|i| format!("/arms/{i}")));
            origins.extend(order.iter().map(|label| format!("/members/{label}")));
            let value = if bad.is_empty() {
                "code".to_string()
            } else {
                format!("({bad}) ? {fallback} : code")
            };
            emit(format!("    drive value = {value}"), origins);
        } else {
            emit(
                "    drive value =".into(),
                vec!["/arms".into(), "/invalid".into()],
            );
            for (index, arm) in arms.iter().enumerate() {
                let mut paths = vec![format!("/arms/{index}")];
                paths.extend(arm.labels.iter().map(|label| format!("/members/{label}")));
                if compact && arm.value == fallback {
                    origins.extend(paths);
                } else {
                    let condition = arm
                        .labels
                        .iter()
                        .map(|label| format!("hit_{label}"))
                        .collect::<Vec<_>>()
                        .join(" | ");
                    emit(format!("        ({condition}) ? {} :", arm.value), paths);
                }
            }
            emit(format!("        {fallback}"), origins);
        }
        emit("}".into(), vec!["/module".into()]);
        (source, lines)
    }
}

#[derive(Serialize)]
struct Trace<'a> {
    format: &'static str,
    module: &'a str,
    spec_sha256: String,
    xumi_sha256: String,
    lines: BTreeMap<usize, Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    compact: Option<bool>,
}

fn generate(path: &str, compact: bool, mode: Mode) -> Result<Option<String>, String> {
    let mut data = Vec::new();
    File::open(path)
        .and_then(|file| file.take(MAX_SPEC + 1).read_to_end(&mut data))
        .map_err(|e| e.to_string())?;
    if data.len() as u64 > MAX_SPEC {
        return Err(format!(
            "E_SIZE #: maximum declaration size is {MAX_SPEC} bytes"
        ));
    }
    let raw = std::str::from_utf8(&data).map_err(|e| format!("E_JSON #: {e}"))?;
    let spec = xumi::strict_json(raw).map_err(|e| {
        let code = if e.to_string().starts_with("duplicate key") {
            "E_DUP"
        } else {
            "E_JSON"
        };
        format!("{code} #: {e}")
    })?;
    let decoder = Decoder::parse(&spec, raw)?;
    let module = decoder.module;
    let (source, lines) = decoder.render(compact);
    if matches!(mode, Mode::Source) {
        return Ok(Some(source));
    }
    let trace = Trace {
        format: "xumi.enum.v1",
        module,
        spec_sha256: digest(&data),
        xumi_sha256: digest(source.as_bytes()),
        lines,
        compact: compact.then_some(true),
    };
    let mut map = serde_json::to_string_pretty(&trace).map_err(|e| e.to_string())?;
    map.push('\n');
    if let Mode::Check(xumi, trace) = mode {
        if fs::read(&xumi).map_err(|e| format!("{xumi}: {e}"))? != source.as_bytes() {
            return Err("E_STALE_SOURCE #: generated Xumi differs".into());
        }
        if fs::read(&trace).map_err(|e| format!("{trace}: {e}"))? != map.as_bytes() {
            return Err("E_STALE_MAP #: declaration or map differs".into());
        }
        Ok(None)
    } else {
        Ok(Some(map))
    }
}
