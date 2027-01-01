//! Each answer is a Xumi file. Only publish a circuit this build can replay.
use crate::vectors;
use std::io::{self, Write};
use std::process::ExitCode;
use xumi::project::Project;

struct Example {
    name: &'static str,
    searches: &'static [&'static str],
    source: &'static str,
    samples: &'static str,
}

const TOPICS: &[Example] = &[
    Example {
        name: "syntax",
        searches: &["arithmetic", "+&"],
        source: include_str!("add.xum"),
        samples: r#"{"inputs":{"a":15,"b":1},"expect":{"sum":16}}"#,
    },
    Example {
        name: "parameters",
        searches: &["where"],
        source: include_str!("top_bit.xum"),
        samples: r#"{"inputs":{"d":8},"expect":{"q":1}}
{"inputs":{"d":7},"expect":{"q":0}}"#,
    },
    Example {
        name: "sync",
        searches: &["mux"],
        source: include_str!("sample.xum"),
        samples: r#"{"inputs":{"rst":1,"en":1,"d":1},"expect":{"q":0}}
{"inputs":{"rst":0,"en":1,"d":1},"before":{"q":0},"expect":{"q":1}}
{"inputs":{"rst":0,"en":0,"d":0},"expect":{"q":1}}"#,
    },
    #[cfg(feature = "static-generate")]
    Example {
        name: "if",
        searches: &["generate"],
        source: include_str!("choose.xum"),
        samples: r#"{"inputs":{"d":0},"expect":{"q":0}}
{"inputs":{"d":1},"expect":{"q":1}}"#,
    },
    #[cfg(all(feature = "static-generate", feature = "named-data"))]
    Example {
        name: "array_collect",
        searches: &["array", "arrays"],
        source: include_str!("swap.xum"),
        samples: r#"{"inputs":{"d":6},"expect":{"q":9}}"#,
    },
    #[cfg(all(feature = "static-generate", feature = "named-data"))]
    Example {
        name: "unpack",
        searches: &["pack", "struct"],
        source: include_str!("layout.xum"),
        samples: r#"{"inputs":{"raw":13},"expect":{"first_field":3,"first_item":1,"from_record":13,"from_array":13}}"#,
    },
    Example {
        name: "cat",
        searches: &["concat"],
        source: include_str!("join_bits.xum"),
        samples: r#"{"inputs":{"upper":5,"lower":2},"expect":{"q":22}}"#,
    },
    Example {
        name: "bit_at",
        searches: &["bit", "bits", "slice"],
        source: include_str!("fields.xum"),
        samples: r#"{"inputs":{"word":40},"expect":{"valid":1,"part":5}}
{"inputs":{"word":48},"expect":{"valid":0,"part":6}}"#,
    },
    #[cfg(feature = "word-ops")]
    Example {
        name: "sar",
        searches: &["invert", "repeat"],
        source: include_str!("shift_word.xum"),
        samples: r#"{"inputs":{"d":13,"flip":1},"expect":{"half":14,"bits_out":2}}
{"inputs":{"d":6,"flip":0},"expect":{"half":3,"bits_out":6}}"#,
    },
    Example {
        name: "ram",
        searches: &["memory", "storage", "read_old"],
        source: include_str!("store_word.xum"),
        samples: r#"{"inputs":{"rst":1,"addr":2,"re":0,"we":0,"d":0},"expect":{"q":0}}
{"inputs":{"rst":0,"addr":2,"re":0,"we":1,"d":9},"expect":{"q":0}}
{"inputs":{"rst":0,"addr":2,"re":1,"we":1,"d":5},"expect":{"q":9}}
{"inputs":{"rst":0,"addr":2,"re":1,"we":0,"d":0},"expect":{"q":5}}"#,
    },
    Example {
        name: "E_SYNTAX",
        searches: &[],
        source: include_str!("store_bit.xum"),
        samples: r#"{"inputs":{"rst":1,"d":1},"expect":{"q":0}}
{"inputs":{"rst":0,"d":1},"before":{"q":0},"expect":{"q":1}}"#,
    },
    Example {
        name: "E_TYPE",
        searches: &["signed", "sint"],
        source: include_str!("less.xum"),
        samples: r#"{"inputs":{"a":0,"b":15},"expect":{"lt":0}}
{"inputs":{"a":15,"b":0},"expect":{"lt":1}}"#,
    },
    Example {
        name: "E_NAME",
        searches: &["reserved", "keyword", "keywords", "low", "high"],
        source: include_str!("swap_halves.xum"),
        samples: r#"{"inputs":{"word":171},"expect":{"q":186}}"#,
    },
    Example {
        name: "E_DIV",
        searches: &[],
        source: include_str!("byte_count.xum"),
        samples: r#"{"inputs":{},"expect":{"bytes":2}}"#,
    },
];

impl Example {
    fn checked(&self) -> Result<String, String> {
        let mut text = self.source.to_owned();
        text.push_str("\n// Check the default settings with: xumi example.xum --sim -\n");
        for row in self.samples.lines() {
            text.push_str(&format!("// {row}\n"));
        }
        let file = "example.xum";
        let sources = [(file.to_owned(), text.clone())].into();
        let validate = || -> xumi::Result<()> {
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

fn index() -> String {
    let mut text = String::from(
        "Usage: xumi explain TOPIC\nSave a checked circuit: xumi explain syntax > example.xum\n\
         Trailing bracketed lists are search terms, not extra syntax.\n",
    );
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
        text.push_str(&format!("  {:15} {summary}", topic.name));
        if !topic.searches.is_empty() {
            text.push_str(&format!(" [{}]", topic.searches.join(", ")));
        }
        text.push('\n');
    }
    text
}

pub(super) fn checked(key: &str) -> Result<(&'static str, String), String> {
    let topic = TOPICS
        .iter()
        .find(|item| item.name == key || item.searches.contains(&key))
        .ok_or_else(|| {
            format!(
                "E_REQUEST: unknown or unavailable topic {key:?} in this build\n{}",
                index()
            )
        })?;
    Ok((topic.name, topic.checked()?))
}

pub(super) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let name = args.next();
    if args.next().is_some() {
        return Err(format!("E_REQUEST: expected one topic\n{}", index()));
    }
    let text = match name.as_deref() {
        None | Some("--help" | "-h") => index(),
        Some(key) => checked(key)?.1,
    };
    io::stdout()
        .write_all(text.as_bytes())
        .map_err(|e| format!("E_IO: {e}"))?;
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
                searches: &[],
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
