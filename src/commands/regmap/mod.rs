//! Generate the local register interface and its software consumers as one unit.
mod design;
mod software;
mod vectors;

use std::collections::HashMap;
use std::fs;
use std::io;
use std::path::Path;
use std::process::ExitCode;
use toml::Value;

const HELP: &str = "Usage: xumi regmap TABLE.toml --out DIR
Generate .xum, .h (C/C++), .rs, .md and .jsonl in a new or empty directory.
Each [[register]] has name, offset (aligned byte address), access (ro/rw/w1c/rc),
optional width (1..32, default 32) and reset (default 0, not allowed for ro).";

#[derive(Clone, Copy, PartialEq, Eq)]
enum Access {
    Ro,
    Rw,
    W1c,
    Rc,
}

impl Access {
    fn writable(self) -> bool {
        matches!(self, Self::Rw | Self::W1c)
    }

    fn has_set(self) -> bool {
        matches!(self, Self::W1c | Self::Rc)
    }

    fn label(self) -> &'static str {
        match self {
            Self::Ro => "ro",
            Self::Rw => "rw",
            Self::W1c => "w1c",
            Self::Rc => "rc",
        }
    }
}

struct Register {
    name: String,
    offset: u32,
    access: Access,
    width: u32,
    mask: u32,
    reset: u32,
}

struct Table {
    module: String,
    registers: Vec<Register>,
}

fn name(value: &Value, key: &str) -> Result<String, String> {
    let valid = |s: &str| {
        s.as_bytes().first().is_some_and(u8::is_ascii_lowercase)
            && s.split('_').all(|part| {
                !part.is_empty()
                    && part
                        .bytes()
                        .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
            })
    };
    value
        .as_str()
        .filter(|s| valid(s))
        .map(String::from)
        .ok_or_else(|| format!("{key}: expected a lower snake_case identifier"))
}

fn number(value: &Value, key: &str, min: u32, max: u32) -> Result<u32, String> {
    value
        .as_integer()
        .and_then(|n| u32::try_from(n).ok())
        .filter(|n| (min..=max).contains(n))
        .ok_or_else(|| format!("{key}: expected an integer in {min}..{max}"))
}

fn parse(text: &str) -> Result<Table, String> {
    let root = text.parse::<toml::Table>().map_err(|e| e.to_string())?;
    if root.len() != 2 || !root.contains_key("module") || !root.contains_key("register") {
        return Err("expected only module and [[register]] entries".into());
    }
    let module = name(&root["module"], "module")?;
    // Only the module is emitted bare. All register names have a role prefix.
    xumi::syntax::module_name(&format!("module {module}"))
        .map_err(|_| format!("module: reserved Xumi name '{module}'"))?;
    let rows = root["register"]
        .as_array()
        .filter(|a| !a.is_empty())
        .ok_or("expected at least one [[register]]")?;
    let mut registers = Vec::with_capacity(rows.len());
    let mut names = HashMap::new();
    let mut addresses = HashMap::new();
    for (i, row) in rows.iter().enumerate() {
        let key = format!("register[{i}]");
        let row = row
            .as_table()
            .filter(|r| {
                ["name", "offset", "access"]
                    .iter()
                    .all(|k| r.contains_key(*k))
            })
            .ok_or_else(|| format!("{key}: expected name, offset and access"))?;
        let extra: Vec<_> = row
            .keys()
            .map(String::as_str)
            .filter(|k| !matches!(*k, "name" | "offset" | "access" | "width" | "reset"))
            .collect();
        if !extra.is_empty() {
            return Err(format!("{key}: unknown key(s): {}", extra.join(", ")));
        }
        let name = name(&row["name"], &format!("{key}.name"))?;
        let offset = number(&row["offset"], &format!("{key}.offset"), 0, u32::MAX)?;
        if offset % 4 != 0 {
            return Err(format!("{key}.offset: {offset:#x} is not word aligned"));
        }
        if let Some(previous) = names.insert(name.clone(), i) {
            return Err(format!(
                "{key}.name: {name} already used by register[{previous}]"
            ));
        }
        if let Some(previous) = addresses.insert(offset, i) {
            return Err(format!(
                "{key}.offset: {offset:#x} overlaps register[{previous}]"
            ));
        }
        let access = match row["access"].as_str() {
            Some("ro") => Access::Ro,
            Some("rw") => Access::Rw,
            Some("w1c") => Access::W1c,
            Some("rc") => Access::Rc,
            _ => return Err(format!("{key}.access: expected ro, rw, w1c or rc")),
        };
        if access == Access::Ro && row.contains_key("reset") {
            return Err(format!(
                "{key}.reset: ro reads a live input and has no reset value"
            ));
        }
        let width = match row.get("width") {
            Some(v) => number(v, &format!("{key}.width"), 1, 32)?,
            None => 32,
        };
        let mask = u32::MAX >> (32 - width);
        let reset = match row.get("reset") {
            Some(v) => number(v, &format!("{key}.reset"), 0, mask)?,
            None => 0,
        };
        registers.push(Register {
            name,
            offset,
            access,
            width,
            mask,
            reset,
        });
    }
    Ok(Table { module, registers })
}

fn publish(table: &Table, dest: &Path) -> io::Result<()> {
    match dest.symlink_metadata() {
        Ok(info) if info.is_dir() && dest.read_dir()?.next().is_none() => (),
        Err(e) if e.kind() == io::ErrorKind::NotFound => (),
        Err(e) => return Err(e),
        _ => return Err(io::Error::other("expected a new or empty output directory")),
    }

    // Stage on the same filesystem. An intervening nonempty directory or link
    // makes rename fail instead of mixing a partial bank into another build.
    let parent = crate::containing_dir(dest);
    fs::create_dir_all(parent)?;
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
    let mut suffix = 0;
    let stage = loop {
        let dir = parent.join(format!(".xumi-regmap-{}-{suffix}", std::process::id()));
        suffix += 1;
        if dir.file_name() == dest.file_name() {
            continue;
        }
        match builder.create(&dir) {
            Ok(()) => break dir,
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e),
        }
    };
    let path = |ext| stage.join(format!("{}.{ext}", table.module));
    let result = (|| {
        fs::write(path("xum"), design::render(table))?;
        software::write(table, &stage)?;
        vectors::write(table, fs::File::create(path("jsonl"))?)?;
        fs::rename(&stage, dest)
    })();
    if result.is_err() {
        fs::remove_dir_all(stage)?;
    }
    result
}

fn generate(source: &str, dest: &Path) -> Result<(), String> {
    let text = fs::read_to_string(source).map_err(|e| e.to_string())?;
    let table = parse(&text)?;
    publish(&table, dest).map_err(|e| format!("{}: {e}", dest.display()))
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut source = None;
    let mut dest = None;
    let mut positional = false;
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--help" | "-h" if !positional => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--" if !positional => positional = true,
            "--out" if !positional => {
                dest = Some(
                    args.next()
                        .filter(|s| s == "-" || !s.starts_with('-'))
                        .ok_or_else(|| format!("E_REGMAP: missing directory for --out\n{HELP}"))?,
                );
            }
            flag if !positional && flag.starts_with("--out=") => dest = Some(flag[6..].into()),
            path if source.is_none() && (positional || path == "-" || !path.starts_with('-')) => {
                source = Some(arg)
            }
            _ => return Err(format!("E_REGMAP: unexpected {arg}\n{HELP}")),
        }
    }
    let (Some(source), Some(dest)) = (source, dest) else {
        return Err(format!(
            "E_REGMAP: expected a register table and --out DIR\n{HELP}"
        ));
    };
    // Strip trailing separators so a directory symlink remains visible to lstat.
    let dest = Path::new(&dest)
        .components()
        .collect::<std::path::PathBuf>();
    generate(&source, &dest).map_err(|e| format!("E_REGMAP: {source}: {e}"))?;
    Ok(ExitCode::SUCCESS)
}
