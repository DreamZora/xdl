use super::{contract::identifier, tools::Ip, Args, Contract, Params, Port, Ports};
use crate::{vectors, Files};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::ir::{Design, Edge, ResetMode, Role, Type};
use xumi::project::{Build, Project};
use xumi::rtl::CellInstance;

pub(super) struct Interface {
    pub ports: Ports,
    pub clock: Option<String>,
    pub reset: Option<String>,
}

impl Interface {
    pub fn from_design(d: &Design) -> Result<Self, String> {
        if d.domains.len() > 1 || d.latch.is_some() {
            return Err(format!(
                "E_MODEL: {} requires a combinational or single-clock interface",
                d.module
            ));
        }
        let (clock, reset) = if let Some(domain) = d.domains.values().next() {
            if domain.edge != Edge::Rising
                || domain.mode != ResetMode::Sync
                || !domain.active_high
                || domain.reset.is_none()
            {
                return Err(format!(
                    "E_MODEL: {} requires a rising clock and synchronous active-high reset",
                    d.module
                ));
            }
            (Some(domain.clock.clone()), domain.reset.clone())
        } else {
            (None, None)
        };
        let mut ports = Ports::new();
        for s in &d.signals {
            let direction = match s.role {
                Role::Input => "input",
                Role::Output { .. } => "output",
                _ => continue,
            };
            identifier(&s.name)?;
            #[cfg(feature = "named-data")]
            if d.layouts.contains_key(&s.name) {
                return Err(format!(
                    "{}:{}:{}: E_PORT: expose a packed scalar for {}.{}",
                    d.source, s.at.line, s.at.column, d.module, s.name
                ));
            }
            ports.insert(
                s.name.clone(),
                Port {
                    direction: direction.into(),
                    signed: matches!(s.ty, Type::Sint(_)),
                    width: s.ty.width(),
                },
            );
        }
        if ["input", "output"]
            .iter()
            .any(|dir| !ports.values().any(|p| p.direction == *dir))
        {
            return Err("E_MODEL: IP comparison requires input and output pins".into());
        }
        Ok(Self {
            ports,
            clock,
            reset,
        })
    }
}

pub(super) fn parameters(values: &xumi::Parameters) -> Result<Params, String> {
    values
        .iter()
        .map(|(name, n)| {
            identifier(name)?;
            let xumi::Parameter::Natural(n) = n else {
                return Err(format!(
                    "E_PARAM: RTL IP requires an integer parameter {name}, got bool"
                ));
            };
            let n = i32::try_from(n)
                .map_err(|_| format!("E_PARAM: expected nonnegative 31-bit {name}, got {n}"))?;
            Ok((name.clone(), n))
        })
        .collect()
}

pub(super) struct Model {
    files: Files,
    pub build: Build,
    pub mapping: Value,
    pub instance: String,
    key: String,
}

impl Model {
    pub fn load(args: &Args, top: &str) -> Result<Self, String> {
        let design = &args.design;
        let files = Files {
            top: top.to_owned(),
            libs: design.libs.clone(),
            library_roots: design.library_roots.clone(),
            libraries: design.libraries.clone(),
            extensions: None,
            output: args.out.clone().or_else(|| args.write_lock.clone()),
            timing: Default::default(),
            images: Default::default(),
        };
        let (build, _) =
            files.build(&mut Project::default(), &design.params, std::iter::empty())?;
        let instance = args.instance.clone().unwrap_or_else(|| build.top.clone());
        let mapping = build
            .cached_rtl_map(true, &["v"])
            .map_err(|e| files.diagnostic(e))?;
        let paths = mapping["paths"]
            .as_object()
            .ok_or("E_SCOPE: instance map exceeds hierarchy limit")?;
        let key = paths
            .get(&instance)
            .and_then(Value::as_str)
            .ok_or_else(|| {
                format!(
                    "E_SCOPE: missing instance {instance:?}, available {:?}",
                    paths.keys().collect::<Vec<_>>()
                )
            })?
            .to_owned();
        if !build.definitions[&key].design.instances.is_empty() {
            return Err(format!("E_SCOPE: {instance} is not a leaf"));
        }
        Ok(Self {
            files,
            build,
            mapping,
            instance,
            key,
        })
    }

    pub fn leaf(&self) -> &Design {
        &self.build.definitions[&self.key].design
    }

    pub fn replay(&self, text: &str) -> Result<Vec<u8>, String> {
        let mut trace = Vec::new();
        let plan = self
            .build
            .simulation_plan()
            .map_err(|e| self.files.diagnostic(e))?;
        vectors::planned_to(plan, false, text, &mut trace).map_err(|e| {
            json!({"code":e.code,"message":self.files.diagnostic(e.clone()),"at":e.at,
                "event":e.context.and_then(|ctx|ctx.event)})
            .to_string()
        })?;
        Ok(trace)
    }

    pub fn bind(&self, cfg: &Contract, ip: &Ip, report: &mut Value) -> Result<String, String> {
        let d = self.leaf();
        let leaf = Interface::from_design(d)?;
        let clock = leaf.clock.as_deref().map(|k| cfg.pin(k));
        let reset = leaf.reset.as_deref().map(|k| cfg.pin(k));
        if cfg.clock.is_some() && (clock != cfg.clock.as_deref() || reset != cfg.reset.as_deref()) {
            return Err(format!(
                "E_MODEL: {} expects physical clock={clock:?} reset={reset:?}",
                self.instance
            ));
        }
        let def = &self.mapping["definitions"][&self.key];
        let mut pins = BTreeMap::new();
        let mut connections = json!({});
        let site = self.instance.rsplit_once('.').map(|(parent, name)| {
            let caller = &self.mapping["paths"][parent];
            &self.mapping["definitions"][caller.as_str().unwrap()]["instances"][name]
        });
        for logical in cfg.pins.keys() {
            if !leaf.ports.contains_key(logical) {
                return Err(format!(
                    "E_PORT: {} has no logical pin {logical}",
                    self.instance
                ));
            }
        }
        for (name, want) in &leaf.ports {
            let physical = cfg.pin(name);
            let got = ip.ports.get(physical);
            let signal = &def["signals"][name];
            if got != Some(want) {
                let at = &signal["source"];
                return Err(format!(
                    "{}:{}:{}: E_PORT: {}.{name} -> {}.{physical}: expected {want:?}, got {got:?}",
                    d.source, at["line"], at["column"], self.instance, cfg.module
                ));
            }
            let spelling = signal["v"]["name"]
                .as_str()
                .ok_or("E_PORT: missing RTL spelling")?;
            if pins
                .insert(physical.to_owned(), spelling.to_owned())
                .is_some()
            {
                return Err(format!("E_PORT: repeated physical pin {physical}"));
            }
            connections[name] = json!({"pin":physical,"source":signal["source"],"adapter":spelling,
                "caller":site.map(|s|&s["pins"][name]),"declaration":ip.unit["netnames"][physical]["attributes"]["src"]});
        }
        if let Some(extra) = ip.ports.keys().find(|k| !pins.contains_key(*k)) {
            return Err(format!("E_PORT: {}: extra RTL port {extra}", self.instance));
        }
        ip.validate_cells(clock)?;
        let selected = CellInstance {
            logical: self.instance.clone(),
            cell: cfg.module.clone(),
            parameters: ip
                .params
                .iter()
                .map(|(k, n)| (k.clone(), n.to_string()))
                .collect(),
            pins,
        };
        let rtl = self
            .build
            .rtl_with_instance("v", true, &selected)
            .map_err(|e| self.files.diagnostic(e))?;
        report["top"] = json!(rtl.symbols[&self.build.top]);
        report["source"] = json!(d.source);
        report["instance"] = json!(self.instance);
        report["definition"] = json!(self.key);
        report["logical_parameters"] = def["parameters"].clone();
        report["binding_line"] = json!(rtl.binding_line);
        report["physical_symbols"] = json!(rtl.symbols);
        report["connections"] = connections;
        report["bound_connections"] = rtl.bound_connections;
        report["clock"] = json!(clock);
        report["reset"] = json!(reset);
        if !self.build.notices().is_empty() {
            report["notices"] = json!(self.build.notices());
        }
        Ok(rtl.text)
    }
}
