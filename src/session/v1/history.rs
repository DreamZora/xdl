//! One successful undo point for opt-in V1 edits. Project always validates
//! and exports the current snapshot. Only replay can select an older plan.
use super::{libraries, Request};
use crate::vectors::ReplayCache;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use xdl::project::Build;

#[derive(Default)]
pub(super) struct Cache {
    pub ordinary: ReplayCache,
    current: Option<Box<Revision>>,
    undo: Option<Box<Revision>>,
}

#[derive(Clone, Copy, serde::Serialize)]
#[serde(rename_all = "lowercase")]
enum Origin {
    Current,
    Undo,
    Project,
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
            && self.build.root().design.parameters == build.root().design.parameters
            && self.bindings == *bindings
            && self.build.images() == build.images()
            && self.build.source_files().eq(build.source_files())
    }

    fn changes(
        &self,
        build: &Build,
        bindings: &libraries::Paths,
        events: bool,
        orc: bool,
    ) -> Value {
        fn sources(b: &Build) -> BTreeMap<&str, &str> {
            b.source_files().collect()
        }
        let old = &self.build;
        #[cfg(feature = "named-data")]
        let mut layouts = Vec::<String>::new();
        #[cfg(not(feature = "named-data"))]
        let layouts = Vec::<String>::new();
        let mut specializations = Vec::new();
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
                layouts.push(format!("{key}.{name}"));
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
                    specializations.push(format!("{key}.{}", call.name));
                }
            }
        }
        json!({
            "sources":changed(&sources(old), &sources(build)),
            "params":changed(&old.root().design.parameters,&build.root().design.parameters),
            "bindings":changed(&self.bindings,bindings),
            "images":changed(old.images(),build.images()),
            "layouts":layouts,
            "specializations":specializations,
            "top":build.top != old.top,
            "mode":self.events != events,
            "engine":self.orc != orc,
        })
    }
}

fn changed<'a, K: Ord, V: PartialEq>(
    a: &'a BTreeMap<K, V>,
    b: &'a BTreeMap<K, V>,
) -> BTreeSet<&'a K> {
    a.keys()
        .chain(b.keys())
        .filter(|key| a.get(*key) != b.get(*key))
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
        run: impl FnOnce(&Build, Option<&mut ReplayCache>) -> xdl::Result<bool>,
    ) -> xdl::Result<(bool, Value)> {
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
            .map(|r| r.changes(build, bindings, events, orc));
        let advice = match self.current.as_ref() {
            Some(old) if old.events != events || old.orc != orc => "compare_same_engine_and_mode",
            Some(old) if old.build.images() != build.images() => "check_memory_initialization",
            Some(old) if old.build.root().design.parameters != build.root().design.parameters => {
                "check_specialized_ports"
            }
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
            json!({
                "plan":if hit {json!(origin)} else {json!("compiled")},
                "mode":if events {"events"} else {"sim"},
                "engine":if orc {"orc"} else {"interpreter"},
                "inputs":match (cached,events) {
                    (false,_)=>"fresh",(true,true)=>"decoded",(true,false)=>"packed"
                },
                "changes":changes,
                "advice":advice,
            }),
        ))
    }
}
