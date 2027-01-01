//! A source design supplies a *specialized port*, not a declaration fragment.
//! Only compiler-owned layouts are rendered. Offline contracts carry values
//! for comparison and cannot select files or introduce Xumi source.
use super::{DesignArgs, Layout, Path};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::fmt::Write;
use std::path::Path as File;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Endpoint {
    source: String,
    port: String,
    config: Option<String>,
}

pub(super) struct Payload {
    pub metadata: Value,
    pub declarations: String,
    pub notices: Vec<String>,
}

impl Endpoint {
    pub fn resolve(&self, contract: &str) -> Result<Payload, String> {
        let file = File::new(contract).with_file_name(&self.source);
        let build = match file.extension().and_then(|s| s.to_str()) {
            Some("xum") if self.config.is_none() => {
                let top = file.to_str().ok_or("expected UTF-8 source path")?;
                DesignArgs::default().snapshot(top.into())?.1
            }
            Some("toml") => {
                crate::commands::project::snapshot(&file, self.config.as_deref(), &[], false, None)?
                    .1
            }
            _ => {
                return Err(
                    "expected a standalone .xum or a .toml project with optional config".into(),
                )
            }
        };
        let signature = build.signature();
        let (direction, pin) = ["inputs", "outputs"]
            .into_iter()
            .find_map(|direction| {
                signature[direction]
                    .as_object()?
                    .iter()
                    .find_map(|(name, pin)| {
                        let path = signature["interface_pins"][name]["path"]
                            .as_str()
                            .unwrap_or(name);
                        (path == self.port).then_some((direction, pin))
                    })
            })
            .ok_or_else(|| format!("{}: no public port {:?}", file.display(), self.port))?;
        let layout = &pin["layout"];
        if !layout.is_object() || layout.get("type").is_some() {
            return Err(format!(
                "{}.{}: expected a named record, enum or array; use width for unsigned words",
                self.source, self.port
            ));
        }
        let mut declarations = String::new();
        declare(layout, &mut BTreeSet::new(), &mut declarations);
        Ok(Payload {
            declarations,
            notices: build.notices().iter().map(ToString::to_string).collect(),
            metadata: json!({
                "source":self.source,"port":self.port,"config":self.config,
                "module":signature["module"],"parameters":signature["parameters"],
                "direction":direction,"at":pin["at"],"layout":layout
            }),
        })
    }
}

// Declarations are local to the generated module. Repeated uses of the same
// nested type share one definition, emitted before every dependent type.
fn declare<'a>(layout: &'a Value, seen: &mut BTreeSet<&'a str>, out: &mut String) -> &'a str {
    let name = layout["name"].as_str().unwrap();
    if !seen.insert(name) {
        return name;
    }
    if let Some(fields) = layout["fields"].as_array() {
        let members = fields
            .iter()
            .map(|f| {
                let ty = match f.get("layout") {
                    Some(inner) => declare(inner, seen, out),
                    None => f["type"].as_str().unwrap(),
                };
                format!("{}: {ty}", f["name"].as_str().unwrap())
            })
            .collect::<Vec<_>>()
            .join(", ");
        writeln!(out, "    struct {name} {{ {members} }}").unwrap();
    } else if let Some(shape) = layout["shape"].as_array() {
        let ty = match layout.get("element_layout") {
            Some(element) => declare(element, seen, out),
            None => layout["element"].as_str().unwrap(),
        };
        let dims = shape
            .iter()
            .map(Value::to_string)
            .collect::<Vec<_>>()
            .join(", ");
        writeln!(out, "    array {name}[{dims}]: {ty}").unwrap();
    } else {
        let members = layout["variants"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect::<Vec<_>>()
            .join(", ");
        writeln!(out, "    enum {name} {{ {members} }}").unwrap();
    }
    name
}

impl Payload {
    pub fn name(&self) -> &str {
        self.metadata["layout"]["name"].as_str().unwrap()
    }

    pub fn width(&self) -> usize {
        self.metadata["layout"]["width"].as_u64().unwrap() as usize
    }

    // One copy per distinct shape, not per instance. A coordinated edit to
    // both ends of every connection is still compared to the source port.
    pub fn contract(&self, path: &Path, l: &Layout) -> Value {
        let item = &self.metadata["layout"];
        let mut types = json!({"item":item});
        let (ingress, link) = if l.merge.is_some() {
            let w = l.word;
            types["lanes"] = json!({
                "name":"Lanes","shape":[l.lanes],"width":w*l.lanes,
                "element":format!("uint[{w}]"),"element_layout":item
            });
            types["beat"] = json!({"name":"Beat","width":w+1,"fields":[
                {"name":"last","low":w,"width":1,"type":"bit"},
                {"name":"data","low":0,"width":w,"type":format!("uint[{w}]"),"layout":item}
            ]});
            ("lanes", "beat")
        } else {
            ("item", "item")
        };
        let mut pins = json!({});
        let mut pair = |site: &str, input: &str, output: &str| {
            pins[format!("{site}.src.data")] = json!(input);
            pins[format!("{site}.dst.data")] = json!(output);
        };
        pair(&path.top, ingress, link);
        for i in 0..path.chain.steps.len() {
            for lane in 0..l.copies(i) {
                let point = format!("{}.{}", path.top, l.instance(&path.chain, i, lane));
                if Some(i) == l.merge {
                    pair(&point, ingress, "item");
                } else {
                    pair(&point, link, link);
                }
            }
        }
        json!({"types":types,"pins":pins})
    }
}
