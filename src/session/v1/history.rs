//! One successful undo point for opt-in V1 edits. Project always validates
//! and exports the current snapshot. Only replay can select an older plan.
use super::{libraries, Request};
use crate::vectors::ReplayCache;
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet};
use xumi::project::Build;

#[derive(Default)]
pub(super) struct Cache {
    pub ordinary: ReplayCache,
    pub buffer: String,
    current: Option<Box<Revision>>,
    undo: Option<Box<Revision>>,
}

#[derive(Clone, Copy)]
enum Origin {
    Current,
    Undo,
    Project,
}

#[derive(Serialize)]
pub(super) struct Report {
    plan: &'static str,
    mode: &'static str,
    engine: &'static str,
    inputs: &'static str,
    changes: Option<Changes>,
    advice: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    fragments: Option<Fragments>,
}

#[derive(Serialize)]
struct Fragments {
    #[serde(flatten)]
    stats: xumi::sim::FragmentStats,
    reason: &'static str,
    jit: &'static str,
}

impl Report {
    pub(super) fn add_fragments(&mut self, stats: xumi::sim::FragmentStats, hit: bool) {
        // Keep all simultaneous changes in edit.changes. Name the leading
        // cause here and separate whole-kernel JIT work from slot linking.
        let reason = match self.changes.as_ref() {
            _ if self.plan == "undo" => "undo",
            Some(c) if c.mode => "mode",
            Some(c) if c.engine => "engine",
            _ if !stats.linked => "whole_plan",
            None => "cold",
            Some(c) if c.top => "top",
            Some(c) if !c.images.is_empty() => "image",
            Some(c) if !c.bindings.is_empty() => "binding",
            Some(c) if !c.params.is_empty() => "parameter",
            Some(c) if !c.layouts.is_empty() => "layout",
            Some(c) if !c.specializations.is_empty() => "specialization",
            _ => "source",
        };
        let jit = match (self.engine, hit) {
            ("orc", true) => "reused",
            ("orc", false) => "compiled",
            _ => "not_requested",
        };
        self.fragments = Some(Fragments { stats, reason, jit });
    }
}

#[derive(Default, Serialize)]
struct Changes {
    sources: BTreeSet<String>,
    bindings: BTreeSet<String>,
    images: BTreeSet<String>,
    params: BTreeSet<String>,
    layouts: Vec<String>,
    specializations: Vec<String>,
    top: bool,
    mode: bool,
    engine: bool,
}

struct Revision {
    // The checked definitions, images, sources and plans in Build are Arc-shared.
    build: Build,
    bindings: libraries::Paths,
    inputs: ReplayCache,
    events: bool,
    orc: bool,
}

impl Revision {
    fn matches(&self, build: &Build, bindings: &libraries::Paths) -> bool {
        // Both revisions passed the normal library, timing and project checks.
        // Bound manifests and whole texts must agree, not just filenames or
        // specialization tags. Board constraints do not change simulation.
        self.build.top == build.top
            && self
                .build
                .root()
                .design
                .same_parameters(&build.root().design)
            && self.bindings == *bindings
            && self.build.images() == build.images()
            && self.build.source_files().eq(build.source_files())
    }

    fn changes(
        &self,
        build: &Build,
        bindings: &libraries::Paths,
        origin: Origin,
        events: bool,
        orc: bool,
    ) -> Changes {
        fn sources(b: &Build) -> BTreeMap<&str, &str> {
            b.source_files().collect()
        }
        let mut delta = Changes {
            mode: self.events != events,
            engine: self.orc != orc,
            ..Default::default()
        };
        // An exact match has already compared the entire manifest. Do not
        // walk its instance tree or materialize two new source indices.
        if matches!(origin, Origin::Current) {
            return delta;
        }
        let old = &self.build;
        delta.sources = changed(&sources(old), &sources(build));
        delta.params = changed(
            &old.root().design.parameters,
            &build.root().design.parameters,
        );
        delta.params.extend(changed(
            &old.root().design.bool_parameters,
            &build.root().design.bool_parameters,
        ));
        delta.bindings = changed(&self.bindings, bindings);
        delta.images = changed(old.images(), build.images());
        delta.top = build.top != old.top;
        for key in &build.order {
            let design = &build.definitions[key].design;
            let Some(before) = old.definitions.get(key) else {
                continue;
            };
            if std::ptr::eq(&before.design, design) {
                continue;
            }
            #[cfg(feature = "named-data")]
            for name in changed(&before.design.layouts, &design.layouts) {
                delta.layouts.push(format!("{key}.{name}"));
            }
            // Report the instance site, not an inferred meaning of the
            // specialization suffix: type and numeric edits both change it.
            let calls = before
                .design
                .instances
                .iter()
                .map(|c| (c.name.as_str(), c.definition.as_str()))
                .collect::<BTreeMap<_, _>>();
            for call in &design.instances {
                if calls
                    .get(call.name.as_str())
                    .is_some_and(|&v| v != call.definition)
                {
                    delta.specializations.push(format!("{key}.{}", call.name));
                }
            }
        }
        delta
    }
}

fn changed<K: Ord + ToString, V: PartialEq>(
    a: &BTreeMap<K, V>,
    b: &BTreeMap<K, V>,
) -> BTreeSet<String> {
    a.keys()
        .filter(|key| a.get(*key) != b.get(*key))
        .chain(b.keys().filter(|key| !a.contains_key(*key)))
        .map(ToString::to_string)
        .collect()
}

impl Cache {
    pub fn forget_edits(&mut self) {
        self.current = None;
        self.undo = None;
    }

    pub fn replay(
        &mut self,
        build: &Build,
        bindings: &libraries::Paths,
        req: &Request,
        run: impl FnOnce(&Build, Option<&mut ReplayCache>) -> xumi::Result<bool>,
    ) -> xumi::Result<(bool, Box<Report>)> {
        let mut fresh = std::mem::take(&mut self.ordinary);
        let (origin, selected, inputs) = if let Some(slot) = self
            .current
            .as_mut()
            .filter(|rev| rev.matches(build, bindings))
        {
            (Origin::Current, &slot.build, &mut slot.inputs)
        } else if let Some(slot) = self
            .undo
            .as_mut()
            .filter(|rev| rev.matches(build, bindings))
        {
            (Origin::Undo, &slot.build, &mut slot.inputs)
        } else {
            (Origin::Project, build, &mut fresh)
        };
        inputs.begin_request();
        let hit = run(selected, Some(inputs))?;
        let cached = inputs.reused();
        let events = req.events.is_some();
        let orc = req.engine.as_deref() == Some("orc");
        let changes = self
            .current
            .as_ref()
            .map(|r| r.changes(build, bindings, origin, events, orc));
        let advice = match changes.as_ref() {
            Some(c) if c.mode || c.engine => "compare_same_engine_and_mode",
            Some(c) if !c.images.is_empty() => "check_memory_initialization",
            Some(c) if !c.params.is_empty() => "check_specialized_ports",
            Some(c) if !c.layouts.is_empty() => "check_payload_layout",
            _ if !hit => "repeat_to_measure_warm_replay",
            _ if orc && !cached => "check_stimulus_cache_limits",
            _ => "reuse_plan_from_reset",
        };
        // A failed edit or a bad expectation cannot evict either good replay.
        match origin {
            Origin::Undo => std::mem::swap(&mut self.current, &mut self.undo),
            Origin::Project => {
                self.undo = self.current.replace(Box::new(Revision {
                    build: build.clone(),
                    bindings: bindings.clone(),
                    inputs: fresh,
                    events,
                    orc,
                }))
            }
            Origin::Current => (),
        }
        let active = self.current.as_mut().expect("successful revision");
        active.events = events;
        active.orc = orc;
        Ok((
            hit,
            Box::new(Report {
                plan: match (hit, origin) {
                    (false, _) => "compiled",
                    (true, Origin::Undo) => "undo",
                    (true, Origin::Current) => "current",
                    (true, Origin::Project) => "project",
                },
                mode: if events { "events" } else { "sim" },
                engine: if orc { "orc" } else { "interpreter" },
                inputs: match (cached, events) {
                    (false, _) => "fresh",
                    (true, true) => "decoded",
                    (true, false) => "packed",
                },
                changes,
                advice,
                fragments: None,
            }),
        ))
    }
}
