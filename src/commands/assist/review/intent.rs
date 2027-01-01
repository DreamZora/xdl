//! An output label is a reason to prioritize a test, never proof that a
//! different test cannot detect a regression. Old plans retain their scope.
use super::{digest, error, invalid, Build, Test};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

mod replay;
use replay::Trigger;

#[derive(Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
enum Kind {
    Feature,
    Fix,
    Refactor,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Spec {
    kind: Kind,
    witness: Option<String>,
    #[serde(default)]
    triggers: BTreeMap<String, Trigger>,
    mutations: Option<String>,
}

// An explicit null must not silently opt out of the stronger checks.
pub(super) fn parse<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Spec>, D::Error> {
    Spec::deserialize(d).map(Some)
}

pub(super) struct Policy {
    spec: Spec,
    detectors: BTreeMap<String, Detector>,
    gaps: Vec<Value>,
}

impl Spec {
    pub(super) fn bind(
        self,
        dir: &Path,
        names: &BTreeSet<String>,
        limits: &BTreeMap<String, u64>,
        identity: &mut Value,
    ) -> Result<Policy, Value> {
        match (&self.kind, &self.witness) {
            (Kind::Refactor, Some(_)) => {
                return Err(invalid("refactor compares both designs; omit witness"))
            }
            (Kind::Refactor, None) | (_, Some(_)) => (),
            (_, None) => return Err(invalid("a fix or feature requires a witness test")),
        }
        for name in self.witness.iter().chain(self.triggers.keys()) {
            if !names.contains(name) {
                return Err(invalid(format!("unknown intent test {name}")));
            }
        }
        let mut policy = Policy {
            spec: self,
            detectors: BTreeMap::new(),
            gaps: Vec::new(),
        };
        if let Some(file) = &policy.spec.mutations {
            let path = dir.join(file);
            let text = std::fs::read_to_string(&path)
                .map_err(|e| error("E_IO", format!("{}: {e}", path.display())))?;
            let report = xumi::strict_json(&text).map_err(invalid)?;
            identity["mutations"] = json!(digest(&text));
            policy.pin_detectors(&report, limits, identity)?;
        }
        Ok(policy)
    }
}

#[derive(Deserialize)]
struct Mutation {
    status: String,
    detected_by: Vec<String>,
    budget: Option<Value>,
}

struct Detector {
    mode: String,
    params: Value,
}

#[derive(Deserialize)]
struct Campaign {
    reference: Value,
    format: String,
    inputs: Value,
    mutants: BTreeMap<String, Mutation>,
}

impl Policy {
    pub(super) fn requirements(&self) -> Value {
        json!(self.spec)
    }

    // Use mutation history only to ADD obligations, never as evidence that
    // today's candidate is correct. Always run the actual checks again.
    fn pin_detectors(
        &mut self,
        report: &Value,
        limits: &BTreeMap<String, u64>,
        identity: &Value,
    ) -> Result<(), Value> {
        let data = Campaign::deserialize(report).map_err(invalid)?;
        if data.format != "xumi-mutants-v1" || data.mutants.is_empty() {
            return Err(invalid("expected an xumi-mutants-v1 campaign with mutants"));
        }
        for (name, m) in data.mutants {
            match m.status.as_str() {
                "equivalent" => continue,
                "detected" if !m.detected_by.is_empty() => (),
                "missed" | "invalid" | "unreachable" | "bounded" | "unknown" | "timeout" => {
                    self.gaps
                        .push(json!({"reason":"mutation","name":name,"status":m.status}));
                    continue;
                }
                _ => return Err(invalid(format!("invalid mutant result for {name}"))),
            }
            for detector in m.detected_by {
                let bound = match detector.as_str() {
                    "@budget" => m.budget.as_ref().is_some_and(|budget| {
                        limits.iter().any(|(key, max)| {
                            budget["metrics"][key].as_u64().is_some_and(|v| v > *max)
                        })
                    }),
                    "@wiring" => {
                        !identity["wiring"].is_null() && identity["wiring"] == data.inputs["wiring"]
                    }
                    test => {
                        let check = &data.reference["tests"][test];
                        let mode = check["mode"].as_str().unwrap_or_default();
                        self.detectors.insert(
                            detector.clone(),
                            Detector {
                                mode: mode.to_owned(),
                                params: check["params"].clone(),
                            },
                        );
                        !identity["tests"][test].is_null()
                            && identity["tests"][test] == data.inputs["inputs"][test]
                    }
                };
                if !bound {
                    self.gaps
                        .push(json!({"reason":"detector_changed","name":name,"test":detector}));
                }
            }
        }
        Ok(())
    }

    pub(super) fn schedule(
        &self,
        tests: &[Test],
        build: &Build,
        focus: Option<&BTreeSet<String>>,
        wiring: &Value,
        full: bool,
    ) -> Audit<'_> {
        let mut gaps = self.gaps.clone();
        if !self.detectors.is_empty() {
            let params = json!(build.root().design.parameter_values());
            for test in tests {
                if let Some(old) = self.detectors.get(&test.name) {
                    let mode = if test.events { "events" } else { "sim" };
                    if old.params != params || old.mode != mode {
                        gaps.push(json!({"reason":"detector_configuration","test":test.name,
                            "required":{"mode":old.mode,"params":old.params},
                            "actual":{"mode":mode,"params":params}}));
                    }
                }
            }
        }
        for pin in wiring["unchecked_changes"].as_array().into_iter().flatten() {
            gaps.push(json!({"reason":"unchecked_connection","path":pin}));
        }
        let reason = |test: &Test| {
            if full {
                Some("full")
            } else if !gaps.is_empty() || wiring["status"] == "failed" {
                Some("coverage_gap")
            } else if focus.is_none() {
                Some("unknown_impact")
            } else if self.spec.witness.as_ref() == Some(&test.name) {
                Some("witness")
            } else if self.detectors.contains_key(&test.name) {
                Some("mutation_detector")
            } else if self.spec.triggers.contains_key(&test.name) {
                Some("trigger")
            } else if test.outputs.is_empty() {
                Some("always")
            } else if !test.outside(focus) {
                Some("affected")
            } else {
                None
            }
        };
        let required: Vec<_> = tests.iter().filter(|t| reason(t).is_some()).collect();
        let mut decisions = BTreeMap::new();
        let mut deferred = BTreeSet::new();
        for test in tests {
            let value = if let Some(why) = reason(test) {
                json!({"run":why})
            } else if let Some(long) = required.iter().find(|long| test.prefix_of(long)) {
                deferred.insert(test.name.clone());
                json!({"defer":"same_prefix","covered_by":long.name})
            } else {
                json!({"run":"distinct_trace"})
            };
            decisions.insert(test.name.clone(), value);
        }
        Audit {
            spec: &self.spec,
            gaps,
            deferred,
            decisions,
            evidence: BTreeMap::new(),
        }
    }
}

impl Test {
    fn prefix_of(&self, other: &Test) -> bool {
        // A prefix starts from the same initial state. Compare complete rows,
        // including expectations, not just equal pin sets or inputs.
        let short = self.text.strip_suffix('\n').unwrap_or(&self.text);
        self.events == other.events
            && other
                .text
                .strip_prefix(short)
                .is_some_and(|tail| tail.is_empty() || tail.starts_with('\n'))
            && short.lines().any(|line| {
                serde_json::from_str::<Value>(line).is_ok_and(|v| v["expect"].is_object())
            })
    }
}

pub(super) struct Audit<'a> {
    spec: &'a Spec,
    pub(super) gaps: Vec<Value>,
    deferred: BTreeSet<String>,
    decisions: BTreeMap<String, Value>,
    evidence: BTreeMap<String, Value>,
}

impl Audit<'_> {
    pub(super) fn deferred(&self, name: &str) -> bool {
        self.deferred.contains(name)
    }

    pub(super) fn check(
        &mut self,
        test: &Test,
        old: &Build,
        new: &Build,
        result: &Value,
    ) -> Result<(), Value> {
        let name = &test.name;
        let witness = self.spec.witness.as_ref() == Some(name);
        let mut evidence = json!({});
        let mut through = usize::MAX;
        if witness && self.spec.kind == Kind::Fix {
            let original = test.run(old)?;
            let e = &original["diagnostic"]["event"];
            if original["diagnostic"]["code"] != "E_MISMATCH"
                || e["expected"].is_null()
                || (!test.outputs.is_empty()
                    && !e["signal"]
                        .as_str()
                        .is_some_and(|p| test.outputs.contains(p)))
            {
                self.gaps
                    .push(json!({"test":name, "reason":"original_failure_not_reproduced"}));
            } else {
                through = e["index"].as_u64().unwrap() as usize;
            }
            evidence["original"] = original;
        }
        if result["status"] == "passed" {
            if self.spec.kind == Kind::Refactor {
                let difference = replay::compare(test, old, new)?;
                if !difference.is_null() {
                    self.gaps
                        .push(json!({"test":name,"reason":"changed_behavior","first":difference}));
                }
                evidence["matched_samples"] = json!(difference.is_null());
            }
            if witness || self.spec.triggers.contains_key(name) {
                let hit = replay::activation(test, new, self.spec.triggers.get(name), through)?;
                if hit.is_null() {
                    self.gaps
                        .push(json!({"test":name,"reason":"uncovered_trigger"}));
                }
                evidence["first_trigger"] = hit;
            }
        }
        if evidence != json!({}) {
            self.evidence.insert(name.clone(), evidence);
        }
        Ok(())
    }

    pub(super) fn report(self) -> Value {
        json!({"kind":self.spec.kind,"witness":self.spec.witness,
               "decisions":self.decisions,"evidence":self.evidence,"uncovered":self.gaps})
    }
}
