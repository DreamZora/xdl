//! The on-disk request is shared with xumi_tools.process, including its
//! negative signal return codes. A replay always gets a fresh sibling.
use super::{diagnostic, duration, supervisor, Observation};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};

const USAGE: &str =
    "Usage: xumi process run --records DIR [--directory DIR] [--input NAME]... [--output NAME]...
                       [--runtime-file PATH]... [--expected-stdout TEXT] [--time-report NAME]
                       [--sample-resources] [--timeout SECONDS] -- TOOL_PATH [ARG...]
       xumi process replay RECORD [--timeout SECONDS]
       xumi process verify RECORD
       xumi process publish RECORD NEW_DIRECTORY
Run only trusted local tools and replay only trusted records. Linux with procfs required.
Inputs and outputs must be distinct local filenames. TOOL_PATH is relative to the caller;
no PATH search. Timeout defaults to 30 s. No shell expansion or automatic retry.";

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
type Hashes = BTreeMap<String, String>;

const FORMAT: &str = "xumi-process-v1";
const EVIDENCE: [&str; 5] = [
    "request.json",
    "observation.json",
    "stdout",
    "stderr",
    "result.json",
];

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Request {
    format: Option<String>,
    argv: Vec<String>,
    inputs: Hashes,
    outputs: Vec<String>,
    timeout: f64,
    executables: Hashes,
    #[serde(default)]
    dependencies: BTreeMap<String, Option<String>>,
    #[serde(default)]
    sample_resources: bool,
    expected_stdout: Option<String>,
    time_report: Option<String>,
    replay_of: Option<PathBuf>,
}

fn digest(path: &Path) -> Result<String> {
    let mut input = File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut h = Sha256::new();
    let mut chunk = vec![0; 65536];
    loop {
        let n = input.read(&mut chunk)?;
        if n == 0 {
            break;
        }
        h.update(&chunk[..n]);
    }
    Ok(h.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

fn regular(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|m| m.is_file())
}

fn absolute(path: &str) -> Result<String> {
    Ok(std::path::absolute(path)?
        .into_os_string()
        .into_string()
        .map_err(|_| "non-UTF-8 tool or dependency path")?)
}

fn save(root: &Path, name: &str, data: &impl Serialize) -> Result<()> {
    let mut bytes = serde_json::to_vec_pretty(data)?;
    bytes.push(b'\n');
    Ok(fs::write(root.join(name), bytes)?)
}

fn check_files<'a>(inputs: impl Iterator<Item = &'a String>, outputs: &'a [String]) -> Result<()> {
    let mut seen = BTreeSet::new();
    for name in inputs.chain(outputs) {
        if Path::new(name).file_name() != Some(name.as_ref()) || !seen.insert(name) {
            return Err(format!(
                "expected distinct local input and output filenames, got {name:?}"
            )
            .into());
        }
    }
    Ok(())
}

fn snapshot(dir: &Path, name: &str, expected: &str, what: &str) -> Result<()> {
    let path = dir.join(name);
    if !regular(&path) || digest(&path)? != expected {
        return Err(format!("recorded {what} changed: {}", path.display()).into());
    }
    Ok(())
}

impl Request {
    fn tool_indices(&self) -> Result<&'static [usize]> {
        let Some(program) = self.argv.first() else {
            return Err("missing tool path".into());
        };
        // A wrapper's return code alone cannot distinguish exit(139)
        // from termination of the wrapped process by signal 11.
        if let Some(file) = &self.time_report {
            if !self.outputs.contains(file)
                || program != "/usr/bin/time"
                || self.argv.len() < 6
                || self.argv[1..5] != ["-f", "%M", "-o", file]
            {
                return Err(
                    "expected --output NAME and /usr/bin/time -f %M -o NAME TOOL ...".into(),
                );
            }
            Ok(&[0, 5])
        } else {
            Ok(&[0])
        }
    }

    fn dependency_errors(&self) -> Vec<&String> {
        self.dependencies
            .iter()
            .filter_map(|(path, previous)| {
                let file = Path::new(path);
                (!file.is_absolute()
                    || previous.is_none()
                    || !file.is_file()
                    || digest(file).ok() != *previous)
                    .then_some(path)
            })
            .collect()
    }

    fn verify_inputs(&self, root: &Path) -> Result<()> {
        check_files(self.inputs.keys(), &self.outputs)?;
        duration(self.timeout)?;
        for (name, want) in &self.inputs {
            snapshot(&root.join("inputs"), name, want, "input")?;
        }
        let tools = self.tool_indices()?;
        if tools.len() != self.executables.len() {
            return Err("missing or extra recorded executable".into());
        }
        for &index in tools {
            let tool = &self.argv[index];
            let path = Path::new(tool);
            let expected = self
                .executables
                .get(tool)
                .ok_or("missing recorded executable digest")?;
            if !path.is_absolute()
                || !path.is_file()
                || digest(path).ok().as_ref() != Some(expected)
            {
                return Err(format!("recorded executable changed: {tool}").into());
            }
        }
        if let Some(file) = self.dependency_errors().first() {
            return Err(format!("recorded runtime dependency changed: {file}").into());
        }
        Ok(())
    }

    fn wrapped_signal(&self, work: &Path, returncode: Option<i32>) -> Option<i32> {
        let report = work.join(self.time_report.as_ref()?);
        if !regular(&report) {
            return None;
        }
        fs::read_to_string(report).ok()?.lines().find_map(|line| {
            let n = line
                .strip_prefix("Command terminated by signal ")?
                .parse::<i32>()
                .ok()?;
            (n > 0 && n.checked_add(128) == returncode).then_some(n)
        })
    }
}

fn attempt_dir(records: &Path) -> Result<PathBuf> {
    fs::create_dir_all(records)?;
    let parent = records.canonicalize()?;
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    for n in 0u64.. {
        let dir = parent.join(format!("attempt-{}-{n}", std::process::id()));
        match builder.create(&dir) {
            Ok(()) => return Ok(dir),
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e.into()),
        }
    }
    unreachable!()
}

fn execute(records: &Path, source: &Path, mut request: Request) -> Result<ExitCode> {
    request.format = Some(FORMAT.to_owned());
    let timeout = duration(request.timeout)?;
    let root = attempt_dir(records)?;
    let work = root.join("work");
    let inputs = root.join("inputs");
    fs::create_dir(&work)?;
    fs::create_dir(&inputs)?;
    for (name, want) in &mut request.inputs {
        let original = source.join(name);
        if !original.is_file() {
            return Err(format!("expected input file: {}", original.display()).into());
        }
        let saved = inputs.join(name);
        fs::copy(original, &saved)?;
        let actual = digest(&saved)?;
        if request.replay_of.is_some() && *want != actual {
            return Err(format!("recorded input changed: {name}").into());
        }
        *want = actual;
        fs::copy(&saved, work.join(name))?;
    }
    save(&root, "request.json", &request)?;
    let mut command = Command::new(&request.argv[0]);
    command
        .args(&request.argv[1..])
        .current_dir(&work)
        .stdout(File::create(root.join("stdout"))?)
        .stderr(File::create(root.join("stderr"))?);
    let report = if request.dependencies.values().any(Option::is_none) {
        // Missing dependencies are a preflight failure. Keep the same
        // evidence layout without launching the tool on incomplete inputs.
        Observation::default()
    } else {
        supervisor::execute(&mut command, timeout, request.sample_resources, None)
            .map_err(|e| format!("supervision failed in {}: {e}", root.display()))?
    };
    save(&root, "observation.json", &report)?;
    let stdout = fs::read(root.join("stdout"))?;
    let log = diagnostic(&fs::read(root.join("stderr"))?, &stdout);
    let signal = report
        .signal()
        .or_else(|| request.wrapped_signal(&work, report.returncode));
    let mut dependencies = request.dependency_errors();
    for (path, expected) in &request.executables {
        if digest(Path::new(path)).as_ref().ok() != Some(expected) {
            dependencies.push(path);
        }
    }
    let mut outputs = Hashes::new();
    let mut missing = Vec::new();
    for name in &request.outputs {
        let path = work.join(name);
        if regular(&path) && fs::metadata(&path)?.len() > 0 {
            outputs.insert(name.clone(), digest(&path)?);
        } else {
            missing.push(name.as_str());
        }
    }
    missing.sort_unstable();
    let mut mismatch = None;
    if let Some(text) = &request.expected_stdout {
        let got = String::from_utf8_lossy(&stdout);
        let actual = got.trim();
        if actual.is_empty() {
            missing.push("<stdout>");
        } else if actual != text {
            mismatch = Some(
                json!({"expected":text,"actual":actual.chars().take(512).collect::<String>()}),
            );
        }
    }
    let status = report
        .failure(signal, log.as_deref())
        .unwrap_or(if !dependencies.is_empty() {
            "dependency_error"
        } else if !missing.is_empty() {
            "missing_output"
        } else if mismatch.is_some() {
            "invalid_output"
        } else {
            "ok"
        });
    let mut result = json!(report);
    let fields = json!({
        "status":status, "signal":signal, "diagnostic":log, "dependency_errors":dependencies,
        "outputs":outputs, "missing":missing, "invalid_stdout":mismatch.is_some(),
        "stdout_mismatch":mismatch,
    });
    result
        .as_object_mut()
        .unwrap()
        .extend(fields.as_object().unwrap().clone());
    save(&root, "result.json", &result)?;
    let mut inventory = Hashes::new();
    for name in EVIDENCE {
        inventory.insert(name.to_owned(), digest(&root.join(name))?);
    }
    save(&root, "inventory.json", &inventory)?;
    result["record"] = json!(root);
    println!("{result}");
    Ok(if status == "ok" {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    })
}

fn start(mut args: impl Iterator<Item = String>) -> Result<ExitCode> {
    let mut records = None;
    let mut source = PathBuf::from(".");
    let mut timeout = 30.;
    let mut inputs = Vec::new();
    let mut outputs = Vec::new();
    let mut dependencies = BTreeMap::new();
    let mut expected_stdout = None;
    let mut time_report = None;
    let mut sample_resources = false;
    let mut seen = BTreeSet::new();
    while let Some(arg) = args.next() {
        if arg == "--" {
            break;
        }
        if !matches!(arg.as_str(), "--input" | "--output" | "--runtime-file")
            && !seen.insert(arg.clone())
        {
            return Err(format!("duplicate {arg}").into());
        }
        let mut value = || {
            args.next()
                .ok_or_else(|| format!("missing value for {arg}"))
        };
        match arg.as_str() {
            "--records" => records = Some(PathBuf::from(value()?)),
            "--directory" => source = PathBuf::from(value()?),
            "--timeout" => timeout = value()?.parse()?,
            "--input" => inputs.push(value()?),
            "--output" => outputs.push(value()?),
            "--runtime-file" => {
                let path = absolute(&value()?)?;
                let file = Path::new(&path);
                let hash = if file.is_file() {
                    Some(digest(file)?)
                } else {
                    None
                };
                dependencies.insert(path, hash);
            }
            "--expected-stdout" => expected_stdout = Some(value()?),
            "--time-report" => time_report = Some(value()?),
            "--sample-resources" => sample_resources = true,
            _ => {
                return Err(
                    format!("unknown argument {arg:?}; expected -- TOOL_PATH [ARG...]").into(),
                )
            }
        }
    }
    let records = records.ok_or("expected --records DIR")?;
    check_files(inputs.iter(), &outputs)?;
    let mut request = Request {
        format: None,
        argv: args.collect(),
        inputs: inputs.into_iter().map(|n| (n, String::new())).collect(),
        outputs,
        timeout,
        executables: Hashes::new(),
        dependencies,
        sample_resources,
        expected_stdout,
        time_report,
        replay_of: None,
    };
    for &index in request.tool_indices()? {
        let path = absolute(&request.argv[index])?;
        if Path::new(&path).is_file() {
            request
                .executables
                .insert(path.clone(), digest(Path::new(&path))?);
        }
        request.argv[index] = path;
    }
    execute(&records, &source, request)
}

#[cfg(target_os = "linux")]
fn publish(work: &Path, outputs: &Hashes, dest: &Path) -> Result<()> {
    use rustix::fs::{renameat_with, RenameFlags, CWD};
    let dest = std::path::absolute(dest)?;
    let staged = attempt_dir(dest.parent().ok_or("expected new output directory")?)?;
    let copy = || -> Result<()> {
        for (name, hash) in outputs {
            let original = work.join(name);
            if !regular(&original) {
                return Err(format!("recorded output changed: {}", original.display()).into());
            }
            let copied = staged.join(name);
            fs::copy(&original, &copied)?;
            if &digest(&copied)? != hash {
                return Err(format!("recorded output changed: {}", original.display()).into());
            }
        }
        renameat_with(CWD, &staged, CWD, &dest, RenameFlags::NOREPLACE)
            .map_err(|e| format!("{}: {e}", dest.display()))?;
        Ok(())
    };
    let result = copy();
    if result.is_err() {
        fs::remove_dir_all(staged)?;
    }
    result
}

#[cfg(not(target_os = "linux"))]
fn publish(_: &Path, _: &Hashes, _: &Path) -> Result<()> {
    Err("process publication requires Linux".into())
}

fn recorded(action: &str, mut args: impl Iterator<Item = String>) -> Result<ExitCode> {
    let root = Path::new(&args.next().ok_or("expected record directory")?).canonicalize()?;
    let mut request: Request = serde_json::from_slice(&fs::read(root.join("request.json"))?)?;
    // Python requests bind the input snapshots, executables and runtime
    // files; they can be replayed but carry no output-log inventory.
    match request.format.as_deref() {
        None if action == "replay" && !root.join("inventory.json").try_exists()? => {}
        Some(FORMAT) => {
            let files: Hashes = serde_json::from_slice(&fs::read(root.join("inventory.json"))?)?;
            for name in EVIDENCE {
                snapshot(
                    &root,
                    name,
                    files.get(name).ok_or("incomplete record inventory")?,
                    "evidence",
                )?;
            }
        }
        _ => {
            return Err(
                "expected a native process record; use replay for trusted legacy requests".into(),
            )
        }
    }
    request.verify_inputs(&root)?;
    if action == "replay" {
        if let Some(flag) = args.next() {
            if flag != "--timeout" {
                return Err(USAGE.into());
            }
            request.timeout = args.next().ok_or("missing timeout")?.parse()?;
        }
        if args.next().is_some() {
            return Err(USAGE.into());
        }
        request.replay_of = Some(root.clone());
        return execute(
            root.parent().ok_or("invalid record path")?,
            &root.join("inputs"),
            request,
        );
    }
    let mut result: Value = serde_json::from_slice(&fs::read(root.join("result.json"))?)?;
    if result["status"] != "ok" {
        return Err(format!("cannot deliver attempt with status {}", result["status"]).into());
    }
    let outputs: Hashes = serde_json::from_value(result["outputs"].clone())?;
    if outputs.len() != request.outputs.len()
        || request
            .outputs
            .iter()
            .any(|name| !outputs.contains_key(name))
    {
        return Err("output inventory mismatch".into());
    }
    let dest = if action == "publish" {
        Some(PathBuf::from(
            args.next().ok_or("expected a new output directory")?,
        ))
    } else {
        None
    };
    if args.next().is_some() {
        return Err(USAGE.into());
    }
    if let Some(dir) = dest {
        if outputs.is_empty() {
            return Err("no output files to publish".into());
        }
        publish(&root.join("work"), &outputs, &dir)?;
        result["published"] = json!(dir);
    } else {
        for (name, hash) in &outputs {
            snapshot(&root.join("work"), name, hash, "output")?;
        }
    }
    result["record"] = json!(root);
    println!("{result}");
    Ok(ExitCode::SUCCESS)
}

pub(super) fn dispatch(
    action: Option<&str>,
    args: impl Iterator<Item = String>,
) -> Result<ExitCode> {
    match action {
        Some("run") => start(args),
        Some(op @ ("replay" | "verify" | "publish")) => recorded(op, args),
        Some("-h" | "--help") => {
            println!("{USAGE}");
            Ok(ExitCode::SUCCESS)
        }
        _ => Err(USAGE.into()),
    }
}
