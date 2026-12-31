//! Deliver a checked physical design and its logical RTL side by side.
use crate::extensions::output::{output_error, Staging};
use crate::{extensions, DesignArgs, Files};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use xumi::project::Project;

mod verify;

const HELP: &str = "Usage: xumi bind TOP --extension DIR ... --device ID --out NEW_DIR
       [--select PACKAGE.BINDING] ... [--model PACKAGE.BINDING=FILE] ...
       [--extension-lock FILE] [--lib FILE] [-P NAME=VALUE] [--library KEY=FILE]
       [--library-root DIR] [--image NAME=FILE] [--timing FILE]
       [--verify --iverilog FILE --vvp FILE]
--verify runs explicit Icarus tools on trusted digital models in both RTL modes.";

#[derive(Default)]
struct Request {
    top: Option<String>,
    design: DesignArgs,
    device: Option<String>,
    out: Option<PathBuf>,
    selected: BTreeSet<String>,
    models: BTreeMap<String, String>,
    verify: bool,
    iverilog: Option<String>,
    vvp: Option<String>,
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut req = Request::default();
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("E_BIND: expected a value after {arg}"))
        };
        match arg.as_str() {
            "--help" | "-h" => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--device" if req.device.is_none() => req.device = Some(take()?),
            "--out" if req.out.is_none() => req.out = Some(take()?.into()),
            "--select" => {
                let key = take()?;
                if !req.selected.insert(key.clone()) {
                    return Err(format!("E_SELECT: duplicate --select {key}"));
                }
            }
            "--model" => {
                let item = take()?;
                let (key, path) = item
                    .split_once('=')
                    .ok_or("E_MODEL: expected PACKAGE.BINDING=FILE")?;
                if path.is_empty() || req.models.insert(key.to_owned(), path.to_owned()).is_some() {
                    return Err(format!("E_MODEL: invalid or duplicate --model {item}"));
                }
            }
            "--verify" if !req.verify => req.verify = true,
            "--iverilog" if req.iverilog.is_none() => req.iverilog = Some(take()?),
            "--vvp" if req.vvp.is_none() => req.vvp = Some(take()?),
            _ if req.design.option(&arg, take)? => {}
            _ if !arg.starts_with('-') && req.top.is_none() => req.top = Some(arg),
            _ => return Err(format!("E_BIND: unexpected argument {arg}\n{HELP}")),
        }
    }
    req.execute()?;
    Ok(ExitCode::SUCCESS)
}

impl Request {
    fn execute(self) -> Result<(), String> {
        let top = self.top.ok_or(HELP)?;
        let device = self.device.ok_or(HELP)?;
        let out = self.out.ok_or(HELP)?;
        let verification = match (self.verify, self.iverilog, self.vvp) {
            (false, None, None) => None,
            (true, Some(iv), Some(vvp)) => Some(verify::Icarus {
                compiler: extensions::native_tool(&iv)?,
                runtime: extensions::native_tool(&vvp)?,
            }),
            _ => return Err("E_SIM: specify --verify --iverilog FILE --vvp FILE together".into()),
        };
        let mut design = self.design;
        let registry = extensions::load(&design.package_dirs, &mut design.libraries)?
            .ok_or("E_EXTENSION: expected --extension DIR")?;
        registry.check_sources(std::iter::once(&top).chain(&design.libs))?;
        if let Some(lock) = &design.lock_file {
            registry.check_lock(lock)?;
        }
        design.libs.sort();
        let files = Files {
            top,
            libs: design.libs,
            libraries: design.libraries,
            library_roots: design.library_roots,
            extensions: Some(registry),
            output: None,
            timing: design.timing,
            images: design.images,
        };
        let extra_inputs = files
            .timing
            .iter()
            .chain(files.images.values())
            .map(|path| crate::read_source(path).map(|text| (path.as_str(), text)))
            .collect::<Result<Vec<_>, _>>()?;
        let (build, members) = files.build(
            &mut Project::default(),
            &design.params,
            self.models.values(),
        )?;
        let mut bundle = files.binding_bundle(&build, &members, &device, &self.selected, true)?;
        let report = &mut bundle.report;
        report["format"] = json!("xumi-physical-bind-v1");
        // The v1 sha256 table has exactly two Verilog entries.
        let sv = report["sha256"]
            .as_object_mut()
            .unwrap()
            .remove("bound.sv")
            .unwrap();
        report["sv_sha256"] = json!({"bound.sv":sv});
        for (lang, field) in [("v", "sha256"), ("sv", "sv_sha256")] {
            let logical = build
                .rtl(lang, true, false)
                .map_err(|e| files.diagnostic(e))?;
            let name = format!("model.{lang}");
            report[field][&name] = json!(extensions::hash(&logical));
            bundle.rtl.insert(name, logical);
        }

        let stage = Staging::new(&out)?;
        let products = &stage.products;
        for (name, text) in &bundle.rtl {
            fs::write(products.join(name), text).map_err(output_error)?;
        }
        let registry = files.extensions.as_ref().unwrap();
        let models = stage_models(registry, report, self.models, products)?;

        if let Some(icarus) = verification {
            icarus.verify(&stage.scratch, report, &bundle.mapping, &bundle.rtl)?;
            // The files checked by the external process must still be the
            // exact generated inputs, not artifacts modified during replay.
            for (name, original) in &bundle.rtl {
                if fs::read(products.join(name)).map_err(output_error)? != original.as_bytes() {
                    return Err(format!("E_CHANGED: {name} changed during verification"));
                }
            }
        }
        for (path, text) in build.source_files().chain(
            extra_inputs
                .iter()
                .map(|(path, text)| (*path, text.as_str())),
        ) {
            if crate::read_source(path)? != text {
                return Err(format!("E_CHANGED: source changed during binding: {path}"));
            }
        }
        registry.recheck(&design.package_dirs, design.lock_file.as_deref())?;
        for (path, (name, hash)) in models {
            for file in [path, products.join(name)] {
                if extensions::digest(&file)? != hash {
                    return Err(format!("E_MODEL: changed model {}", file.display()));
                }
            }
        }
        fs::write(products.join("binding.json"), format!("{report:#}\n")).map_err(output_error)?;
        stage.publish()?;
        for notice in build.notices() {
            eprintln!("{notice}");
        }
        println!("{}", out.join("binding.json").display());
        Ok(())
    }
}

// A single file may provide several cells. Include it only once in each
// compilation, but require every selected binding to pin the same content.
type Models = BTreeMap<PathBuf, (String, String)>;

fn stage_models(
    registry: &extensions::Registry,
    report: &mut Value,
    mut external: BTreeMap<String, String>,
    dir: &Path,
) -> Result<Models, String> {
    fs::create_dir(dir.join("models")).map_err(output_error)?;
    let mut models = Models::new();
    for leaf in report["definitions"].as_object_mut().unwrap().values_mut() {
        let key = leaf["binding"].as_str().unwrap();
        let (path, expected) = registry.binding_model(key, leaf, &mut external)?;
        let file = if let Some((file, digest)) = models.get(&path) {
            if digest != &expected {
                return Err(format!(
                    "E_MODEL: {key}: conflicting model digests for {}",
                    path.display()
                ));
            }
            file.clone()
        } else {
            if !path.is_file() || path.to_str().is_none() {
                return Err(format!(
                    "E_MODEL: {key}: expected regular file with UTF-8 path {}",
                    path.display()
                ));
            }
            let data =
                fs::read(&path).map_err(|e| format!("E_MODEL: {key}: {}: {e}", path.display()))?;
            if extensions::hash(&data) != expected {
                return Err(format!("E_MODEL: {key}: changed model {}", path.display()));
            }
            let file = format!("models/{}.v", models.len());
            fs::write(dir.join(&file), data).map_err(output_error)?;
            models.insert(path.clone(), (file.clone(), expected.clone()));
            file
        };
        leaf["model"] = json!({"path":path,"file":file,"sha256":expected});
    }
    if let Some(key) = external.keys().next() {
        return Err(format!("E_MODEL: unused --model {key}"));
    }
    Ok(models)
}
