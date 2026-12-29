//! Keep each specialization once. Call sites retain local connections and
//! source spans even when their execution plans share a child definition.
use super::{dump, interface, location, signal_type};
use crate::ir::{Design, Role};
use crate::project::Build;
use serde_json::{json, Map, Value};

pub(super) fn instances(design: &Design) -> Value {
    let mut instances = Map::new();
    for call in &design.instances {
        instances.insert(
            call.name.clone(),
            json!({
                "definition": call.definition, "at": location(call.at), "domain": call.domain,
                "controls": call.controls, "inputs": call.inputs, "outputs": call.outputs
            }),
        );
        if call.domains.len() > 1 {
            instances[&call.name]["domains"] = json!(call.domains);
        }
    }
    Value::Object(instances)
}

impl Build {
    /// Interface of the top specialization, without internal nodes or state.
    pub fn signature(&self) -> Value {
        self.definition_signature(&self.top)
    }

    fn definition_signature(&self, symbol: &str) -> Value {
        let design = &self.definitions[symbol].design;
        let mut inputs = Map::new();
        let mut outputs = Map::new();
        for signal in &design.signals {
            let ports = match signal.role {
                Role::Input => &mut inputs,
                Role::Output { .. } => &mut outputs,
                _ => continue,
            };
            ports.insert(signal.name.clone(), signal_type(signal));
            #[cfg(feature = "named-data")]
            if let Some(layout) = design.layouts.get(&signal.name) {
                ports.get_mut(&signal.name).unwrap()["layout"] = super::data_layout(layout);
            }
        }
        let constraints = self
            .module(symbol)
            .constraints
            .iter()
            .map(|expr| json!({"text": expr.to_string(), "at": location(expr.at)}))
            .collect();
        let mut result = interface(design);
        result["format"] = json!(if super::signed_words(design) {
            "xdl-signature-v2"
        } else {
            "xdl-signature-v1"
        });
        #[cfg(feature = "named-data")]
        if let Some(layouts) = &self.definitions[symbol].type_arguments {
            let arguments = layouts
                .iter()
                .map(|(formal, layout)| (formal.clone(), super::data_layout(layout)))
                .collect();
            result["type_parameters"] = Value::Object(arguments);
            let constraints = &self.module(symbol).type_constraints;
            if !constraints.is_empty() {
                result["type_constraints"] = Value::Object(
                    constraints
                        .iter()
                        .map(|(name, kind)| {
                            (
                                name.clone(),
                                json!({"kind": kind.text, "at": location(kind.at)}),
                            )
                        })
                        .collect(),
                );
            }
        }
        result["inputs"] = Value::Object(inputs);
        result["outputs"] = Value::Object(outputs);
        result["constraints"] = Value::Array(constraints);
        result
    }

    /// Inspect the reachable dependency graph. Node IDs belong to one definition.
    pub fn dump(&self) -> Value {
        let mut definitions = Map::new();
        for (symbol, compilation) in &self.definitions {
            let mut graph = dump(&compilation.design);
            let signature = self.definition_signature(symbol);
            if !self.module(symbol).constraints.is_empty() {
                graph["constraints"] = signature["constraints"].clone();
            }
            for field in ["type_parameters", "type_constraints"] {
                if let Some(args) = signature.get(field) {
                    graph[field] = args.clone();
                }
            }
            graph["signature"] = signature;
            definitions.insert(symbol.clone(), graph);
        }
        let signed = definitions
            .values()
            .any(|item| item["format"] == "xdl-ir-v2");
        let format = if signed {
            "xdl-project-v2"
        } else {
            "xdl-project-v1"
        };
        let mut result = json!({"format": format, "top": self.top});
        result["definitions"] = Value::Object(definitions);
        result
    }
}
