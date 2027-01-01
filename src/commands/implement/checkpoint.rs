//! The checksum detects damaged records. Neither it nor a matching device
//! identity authenticates a proposed placement; the PIR checker still runs.
use super::{digest, Target};
use serde::{Deserialize, Serialize};
use serde_json::{json, value::RawValue, Value};
use std::{fs, path::Path};
use xumi::fabric::pir::incremental::Proposal;

const FORMAT: &str = "xumi.physical";
const VERSION: u32 = 1;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct State {
    pub controls: Value,
    pub design: Value,
    pub proposal: Proposal,
    // Never accept a score table from disk as evidence of optimality.
    #[serde(skip)]
    pub ranking: Option<Value>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Envelope<'a> {
    format: String,
    version: u32,
    sha256: String,
    #[serde(borrow)]
    payload: &'a RawValue,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Payload<K> {
    physical_sha256: String,
    state: K,
}

impl Target<'_> {
    // A schema 1 graph is covered by the validated switches.bin digest.
    // Named switches are inline. The packet recipe is deliberately excluded:
    // a new framing rule need not invalidate a physically identical graph.
    fn physical_id(&self) -> &str {
        self.physical_id.get_or_init(|| {
            let d = self.fabric.device;
            let graph = d.switches_sha256.is_empty().then_some(self.fabric.graph);
            let mut bindings = self.bindings.clone();
            if let Some(modes) = bindings.get_mut("modes").and_then(Value::as_object_mut) {
                for mode in modes.values_mut() {
                    mode.as_object_mut().expect("mode").remove("line");
                }
            }
            for key in ["sites", "switches"] {
                if let Some(entries) = bindings.get_mut(key).and_then(Value::as_array_mut) {
                    for entry in entries {
                        entry.as_object_mut().expect("binding").remove("line");
                    }
                }
            }
            let facts = (
                d.schema,
                &d.part,
                &d.package,
                &d.revision,
                &d.switches_sha256,
                d.lut_inputs,
                d.wires,
                d.bits,
                &d.ones,
                &d.sites,
                &d.timing,
                graph,
                &bindings,
            );
            digest(serde_json::to_vec(&facts).expect("serializable device facts"))
        })
    }

    pub(super) fn resume(&self, path: &Path) -> Result<(State, bool), String> {
        let fail = |message: String| format!("E_CHECKPOINT: {}: {message}", path.display());
        let bytes = fs::read(path).map_err(|e| fail(e.to_string()))?;
        let document: Envelope<'_> =
            serde_json::from_slice(&bytes).map_err(|e| fail(e.to_string()))?;
        if document.format != FORMAT || document.version != VERSION {
            return Err(fail(format!("expected {FORMAT} version {VERSION}")));
        }
        if document.sha256 != digest(document.payload.get()) {
            return Err(fail("integrity mismatch".into()));
        }
        let saved: Payload<State> =
            serde_json::from_str(document.payload.get()).map_err(|e| fail(e.to_string()))?;
        Ok((saved.state, saved.physical_sha256 == self.physical_id()))
    }

    pub(super) fn checkpoint(&self, state: &State) -> Result<Vec<u8>, String> {
        let err = |e| format!("E_CHECKPOINT: {e}");
        let payload = serde_json::value::to_raw_value(&Payload {
            physical_sha256: self.physical_id().to_owned(),
            state,
        })
        .map_err(err)?;
        serde_json::to_vec(&Envelope {
            format: FORMAT.into(),
            version: VERSION,
            sha256: digest(payload.get()),
            payload: &payload,
        })
        .map_err(err)
    }
}

// Only remove provenance from the known timing report fields. In particular,
// do not remove a user-named signal from an arbitrary map because it is named
// "line" or "source". Recheck timing against the original IR on every hit.
pub(super) fn timing_key(timing: &Value) -> Value {
    let mut result = json!({});
    for key in ["clocks", "requirements", "io_budgets", "clock_bindings"] {
        let mut records = timing[key].clone();
        for record in records.as_array_mut().expect("timing report arrays") {
            let entry = record.as_object_mut().expect("timing record");
            for field in ["source", "declared_at", "defined_at", "file", "call"] {
                entry.remove(field);
            }
            if key != "clock_bindings" {
                entry.remove("sources");
            } else if let Some(sources) = entry.get_mut("sources").and_then(Value::as_array_mut) {
                for source in sources {
                    let origin = source.as_object_mut().expect("clock source");
                    for field in ["line", "column", "end_column", "defined_at", "file"] {
                        origin.remove(field);
                    }
                }
            }
        }
        result[key] = records;
    }
    result
}
