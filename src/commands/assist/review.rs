//! Bind a review plan and its actual test inputs to the source snapshot.
//! A draft only ever exists in a local Project; compare and check precisely
//! that elaboration, without asking another process to reread sources.
mod compact;
mod context;
mod intent;

use super::{digest, error, invalid, io_error, read_source, Config, Graph};
use crate::commands::wiring;
use crate::session::v1::Inspection;
use crate::vectors;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use xumi::project::Build;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Spec {
    tests: Vec<Case>,
    #[serde(default, deserialize_with = "intent::parse")]
    intent: Option<intent::Spec>,
    #[serde(default)]
    limits: BTreeMap<String, u64>,
    wiring: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    name: String,
    sim: Option<String>,
    events: Option<String>,
    #[serde(default)]
    outputs: BTreeSet<String>,
}

struct Test {
    name: String,
    path: PathBuf,
    events: bool,
    outputs: BTreeSet<String>,
    text: Arc<str>,
}

// Deduplicate plan inputs by path only within a single immutable load.
// Across requests equality of the entire text is required before reuse.
#[derive(Clone)]
pub(super) struct Stimulus {
    text: Arc<str>,
    digest: String,
}

pub(super) type Stimuli = BTreeMap<PathBuf, Stimulus>;

pub(super) struct Plan {
    intent: Option<intent::Policy>,
    pub(super) stimuli: Stimuli,
    retained: usize,
    pub identity: Value,
    tests: Vec<Test>,
    limits: BTreeMap<String, u64>,
    pub(super) wiring: Option<(String, Value)>,
}

impl Plan {
    pub(super) fn reuse(&self) -> Value {
        json!({"read": self.stimuli.len(), "shared": self.tests.len() - self.stimuli.len(),
               "retained": self.retained})
    }

    pub fn load(file: &str, previous: &Stimuli) -> Result<Self, Value> {
        let base = crate::containing_dir(Path::new(file));
        let text = read_source(file).map_err(invalid)?;
        let spec: Spec = serde_json::from_value(
            xumi::strict_json(&text).map_err(|e| invalid(format!("{file}: {e}")))?,
        )
        .map_err(|e| invalid(format!("{file}: {e}")))?;
        if spec.tests.is_empty() {
            return Err(invalid("review requires a nonempty tests list"));
        }
        let mut identity = json!({"file":file,"plan":digest(text)});
        let mut names = BTreeSet::new();
        let mut tests = Vec::new();
        let mut stimuli = Stimuli::new();
        let mut retained = 0;
        for case in spec.tests {
            if case.name.trim().is_empty() || !names.insert(case.name.clone()) {
                return Err(invalid("review test names must be nonempty and unique"));
            }
            let (name, events) = match (case.sim, case.events) {
                (Some(path), None) => (path, false),
                (None, Some(path)) => (path, true),
                _ => return Err(invalid(format!("{}: supply sim or events", case.name))),
            };
            let path = base.join(name);
            use std::collections::btree_map::Entry;
            let item = match stimuli.entry(path.clone()) {
                Entry::Occupied(e) => e.into_mut(),
                Entry::Vacant(e) => {
                    let text = std::fs::read_to_string(&path)
                        .map_err(|e| error("E_IO", format!("{}: {e}", path.display())))?;
                    let item = if let Some(old) = previous.get(&path).filter(|s| *s.text == text) {
                        retained += 1;
                        old.clone()
                    } else {
                        Stimulus {
                            digest: digest(&text),
                            text: text.into(),
                        }
                    };
                    e.insert(item)
                }
            };
            identity["tests"][&case.name] = json!(item.digest);
            tests.push(Test {
                name: case.name,
                path,
                events,
                outputs: case.outputs,
                text: item.text.clone(),
            });
        }
        let wiring = if let Some(name) = spec.wiring {
            let path = base.join(name);
            let text = std::fs::read_to_string(&path).map_err(io_error)?;
            identity["wiring"] = json!(digest(&text));
            Some((
                path.display().to_string(),
                xumi::strict_json(&text).map_err(invalid)?,
            ))
        } else {
            None
        };
        let intent = spec
            .intent
            .map(|intent| intent.bind(base, &names, &spec.limits, &mut identity))
            .transpose()?;
        Ok(Self {
            intent,
            identity,
            stimuli,
            retained,
            tests,
            limits: spec.limits,
            wiring,
        })
    }

    pub fn compare(
        &self,
        cfg: &Config,
        original: &Inspection,
        candidate: Option<(Inspection, Value)>,
    ) -> Result<Value, Value> {
        let old = Graph::dependencies(&original.ir).map_err(invalid)?;
        let mut context = if cfg.compact {
            Value::Null
        } else {
            context::excerpt(&old, original, cfg.path.as_deref(), cfg)?
        };
        let Some((mut next, changes)) = candidate else {
            if cfg.compact {
                context = compact::baseline(cfg, &old, original, &self.tests)?;
            }
            return Ok(json!({"status":"context", "context":context,
                    "tests":self.tests.iter().map(|t| &t.name).collect::<Vec<_>>(),
                    "limits":self.limits,"wiring":self.wiring.as_ref().map(|(path,_)|path)}));
        };

        let diff = crate::diff::compare(&original.build, &next.build).map_err(invalid)?;
        let graph = Graph::dependencies(&next.ir).map_err(invalid)?;
        let focus = context::affected(&old, &graph, &diff);
        let outputs = context::outputs(&graph);
        for test in &self.tests {
            if let Some(pin) = test.outputs.difference(&outputs).next() {
                return Err(invalid(format!(
                    "{}: unknown candidate output {pin}",
                    test.name
                )));
            }
        }

        let metrics = &diff["new"]["metrics"];
        let mut violations = Vec::new();
        for (key, maximum) in &self.limits {
            let actual = metrics[key]
                .as_u64()
                .ok_or_else(|| invalid(format!("unknown diff metric {key}")))?;
            if actual > *maximum {
                violations.push(json!({"metric":key,"max":maximum,"actual":actual}));
            }
        }
        let mut failed = !violations.is_empty();
        let (mut connections, covered) = if let Some((path, spec)) = &self.wiring {
            let build = next.wiring.take().unwrap_or_else(|| next.build.clone());
            match wiring::review(build, spec.clone(), path) {
                Ok(checked) => checked,
                Err(e) => {
                    failed = true;
                    (
                        json!({"status":"failed","diagnostic":error("E_WIRING",e)}),
                        BTreeSet::new(),
                    )
                }
            }
        } else {
            (json!({"status":"not_requested"}), BTreeSet::new())
        };
        // A passing trace cannot establish the origin of two equal inputs.
        // Do not guess the intended wire or count missing rules as matches.
        if connections["status"] != "failed" {
            let unchecked: Vec<_> = diff["changes"]
                .as_array()
                .unwrap()
                .iter()
                .filter(|change| change["kind"] == "connection" && !change["new"].is_null())
                .filter_map(|change| change["path"].as_str())
                .filter(|path| !covered.contains(*path))
                .collect();
            connections["unchecked_changes"] = json!(unchecked);
        }

        let mut audit = self.intent.as_ref().map(|policy| {
            policy.schedule(
                &self.tests,
                &next.build,
                focus.as_ref(),
                &connections,
                cfg.full,
            )
        });
        let mut results = BTreeMap::new();
        let mut deferred = Vec::new();
        let mut selected = Vec::new();
        for test in &self.tests {
            let skip = if let Some(audit) = &audit {
                audit.deferred(&test.name)
            } else {
                !cfg.full && test.outside(focus.as_ref())
            };
            if skip {
                deferred.push(&test.name);
            } else {
                selected.push(&test.name);
                let result = test.run(&next.build)?;
                failed |= result["status"] != "passed";
                if let Some(audit) = &mut audit {
                    audit.check(test, &original.build, &next.build, &result)?;
                }
                results.insert(&test.name, result);
            }
        }
        if selected.is_empty() {
            return Err(invalid(
                "no selected tests cover the changed outputs; run --full",
            ));
        }
        let scope = if deferred.is_empty() {
            "full"
        } else {
            "focused"
        };
        failed |= audit.as_ref().is_some_and(|a| !a.gaps.is_empty());
        if cfg.compact {
            // Follow plan order, not the lexicographic order of result keys.
            let failure = self.tests.iter().find_map(|test| {
                results
                    .get(&test.name)?
                    .get("diagnostic")
                    .map(|d| (test, d))
            });
            context = compact::view(cfg, &graph, &next, failure)?;
        }
        let mut report = json!({
            "status":if failed {"rejected"} else {"checked"},
            "context":context,"overlays":changes,"diff":diff,
            "edit":{"rebuilt":next.build.rebuilt,"reused":next.build.reused},
            "impacted_outputs":focus,"selection":{"scope":scope,"selected":selected,"deferred":deferred},
            "tests":results,"wiring":connections,
            "budget":{"basis":"logical_ir","limits":self.limits,"violations":violations},
            "draft":if failed {"discarded"} else {"preview"}
        });
        if let Some(audit) = audit {
            report["intent"] = audit.report();
        }
        if cfg.compact {
            compact::fold(&mut report["diff"]);
        }
        Ok(report)
    }
}

// planned_to emits one complete JSONL record per flush. Keep only the
// summary instead of parsing the input twice or retaining an unbounded log.
#[derive(Default)]
struct LastRecord(Vec<u8>);

impl Write for LastRecord {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        if self.0.ends_with(b"\n") {
            self.0.clear();
        }
        self.0.extend_from_slice(bytes);
        Ok(bytes.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

impl Test {
    fn outside(&self, focus: Option<&BTreeSet<String>>) -> bool {
        !self.outputs.is_empty() && focus.is_some_and(|pins| pins.is_disjoint(&self.outputs))
    }

    fn run(&self, build: &Build) -> Result<Value, Value> {
        if self.text.lines().nth(100_000).is_some() {
            return Err(invalid(format!("{}: too many rows", self.name)));
        }
        let mut last = LastRecord::default();
        let plan = build
            .simulation_plan()
            .map_err(|e| error(e.code, e.message))?;
        let mut result = json!({"source":self.path,"mode":if self.events {"events"} else {"sim"}});
        match vectors::planned_to(plan, self.events, &self.text, &mut last) {
            Ok(()) => {
                let summary: Value =
                    serde_json::from_slice(&last.0).expect("successful replay summary");
                if summary["checked"] == 0 {
                    return Err(invalid(format!("{}: no expected observations", self.name)));
                }
                result["status"] = json!("passed");
                result["samples"] = summary[if self.events { "events" } else { "samples" }].clone();
                result["checked"] = summary["checked"].clone();
            }
            Err(e) => {
                result["status"] = json!("failed");
                result["diagnostic"] = json!({"code":e.code,"message":e.message,"source":e.source.as_ref().unwrap_or(&build.root().design.source),
                    "at":e.at, "event":e.context.and_then(|c|c.event)});
            }
        }
        Ok(result)
    }
}
