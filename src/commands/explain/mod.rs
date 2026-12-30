//! Each answer is an XDL file. Only publish a circuit this build can replay.
use crate::vectors;
use std::io::{self, Write};
use std::process::ExitCode;
use xdl::project::Project;

struct Example {
    name: &'static str,
    source: &'static str,
    samples: &'static str,
}

const TOPICS: &[Example] = &[
    Example {
        name: "syntax",
        source: include_str!("add.xdl"),
        samples: r#"{"inputs":{"a":15,"b":1},"expect":{"sum":16}}"#,
    },
    Example {
        name: "parameters",
        source: include_str!("top_bit.xdl"),
        samples: r#"{"inputs":{"d":8},"expect":{"q":1}}
{"inputs":{"d":7},"expect":{"q":0}}"#,
    },
    Example {
        name: "sync",
        source: include_str!("sample.xdl"),
        samples: r#"{"inputs":{"rst":1,"en":1,"d":1},"expect":{"q":0}}
{"inputs":{"rst":0,"en":1,"d":1},"before":{"q":0},"expect":{"q":1}}
{"inputs":{"rst":0,"en":0,"d":0},"expect":{"q":1}}"#,
    },
    #[cfg(feature = "static-generate")]
    Example {
        name: "if",
        source: include_str!("choose.xdl"),
        samples: r#"{"inputs":{"d":0},"expect":{"q":0}}
{"inputs":{"d":1},"expect":{"q":1}}"#,
    },
    #[cfg(all(feature = "static-generate", feature = "named-data"))]
    Example {
        name: "array_collect",
        source: include_str!("swap.xdl"),
        samples: r#"{"inputs":{"d":6},"expect":{"q":9}}"#,
    },
    Example {
        name: "E_SYNTAX",
        source: include_str!("store_bit.xdl"),
        samples: r#"{"inputs":{"rst":1,"d":1},"expect":{"q":0}}
{"inputs":{"rst":0,"d":1},"before":{"q":0},"expect":{"q":1}}"#,
    },
    Example {
        name: "E_TYPE",
        source: include_str!("less.xdl"),
        samples: r#"{"inputs":{"a":0,"b":15},"expect":{"lt":0}}
{"inputs":{"a":15,"b":0},"expect":{"lt":1}}"#,
    },
    Example {
        name: "E_DIV",
        source: include_str!("byte_count.xdl"),
        samples: r#"{"inputs":{},"expect":{"bytes":2}}"#,
    },
];

impl Example {
    fn checked(&self) -> Result<String, String> {
        let mut text = self.source.to_owned();
        text.push_str("\n// Check the default settings with: xdl example.xdl --sim -\n");
        for row in self.samples.lines() {
            text.push_str(&format!("// {row}\n"));
        }
        let file = "example.xdl";
        let sources = [(file.to_owned(), text.clone())].into();
        let validate = || -> xdl::Result<()> {
            let build = Project::default().build(&sources, file, &Default::default())?;
            vectors::planned_to(build.simulation_plan()?, false, self.samples, io::sink())
        };
        validate().map_err(|e| {
            format!(
                "E_EXAMPLE: {} failed validation at {}:{}: {}: {}",
                self.name, e.at.line, e.at.column, e.code, e.message
            )
        })?;
        Ok(text)
    }
}

pub(super) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let name = args.next();
    if args.next().is_some() {
        return Err("E_REQUEST: expected one topic; see xdl explain --help".into());
    }
    match name.as_deref() {
        None | Some("--help" | "-h") => {
            println!("Usage: xdl explain TOPIC\nSave a checked circuit: xdl explain syntax > example.xdl");
            for topic in TOPICS {
                let title = topic
                    .source
                    .lines()
                    .next()
                    .unwrap()
                    .trim_start_matches("// ");
                let summary = title
                    .strip_prefix(topic.name)
                    .and_then(|s| s.strip_prefix(": "))
                    .unwrap_or(title);
                println!("  {:15} {summary}", topic.name);
            }
        }
        Some(key) => {
            let topic = TOPICS.iter().find(|item| item.name == key).ok_or_else(|| {
                format!("E_REQUEST: unknown or unavailable topic {key:?} in this build; see xdl explain --help")
            })?;
            io::stdout()
                .write_all(topic.checked()?.as_bytes())
                .map_err(|e| format!("E_IO: {e}"))?;
        }
    }
    Ok(ExitCode::SUCCESS)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stale_source_and_bad_expectations_are_not_published() {
        for (source, code) in [
            ("module broken(out q: bit) { drive q = ghost }", "E_NAME"),
            ("module broken(out q: bit) { drive q = 0 }", "E_MISMATCH"),
        ] {
            let example = Example {
                name: "broken",
                source,
                samples: r#"{"inputs":{},"expect":{"q":1}}"#,
            };
            let error = example.checked().unwrap_err();
            assert!(
                error.starts_with("E_EXAMPLE") && error.contains(code),
                "{error}"
            );
        }
    }
}
