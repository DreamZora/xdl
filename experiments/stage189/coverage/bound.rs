//! Exercise the native timing API on actual routed sinks, without converting
//! the legacy package or turning the timing projection into a physical target.
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::Write;
use std::path::Path;
use xumi::fabric::{timing::analyze_bound, Circuit, Device, Edge, Graph, Layout, Wire};
use xumi::project::{Build, Project};

const CORNERS: [&str; 2] = ["best_spd", "worst_spd"];

#[derive(Deserialize)]
struct Route {
    from: usize,
    from_pin: String,
    to: usize,
    to_pin: String,
    hops: Vec<(Wire, usize)>,
    ps: Option<[u32; 2]>,
}

#[derive(Deserialize)]
struct Corner {
    routes: Vec<Route>,
    cells: Vec<Value>,
    internal: Vec<Value>,
    #[serde(default)]
    outputs: Vec<Value>,
    #[serde(default)]
    missing_io: Vec<(usize, usize, String)>,
    clock_insertions_ps: BTreeMap<usize, Option<[u32; 2]>>,
}

fn system_build(dir: &Path, case: &str, variant: &str) -> Build {
    let files = match case {
        "toll" => ["toll.xum", "ticket_slot.xum", "fare.xum"],
        "alarm" => ["alarm.xum", "detector.xum", "sample_log.xum"],
        _ => unreachable!(),
    };
    let sources = files
        .into_iter()
        .map(|name| (name.to_owned(), fs::read_to_string(dir.join(name)).unwrap()))
        .collect();
    let mut params = xumi::Parameters::new();
    if variant == "hand" {
        params.insert("HAND".into(), xumi::Parameter::Bool(true));
    }
    let timing = fs::read_to_string(dir.join("window.xumt")).unwrap();
    Project::default()
        .build_configured(
            &sources,
            files[0],
            &params,
            &[("window.xumt", &timing)],
            &BTreeMap::new(),
            &BTreeMap::new(),
        )
        .unwrap()
}

fn build(dir: &Path, case: &str) -> Build {
    let source = format!("{case}.xum");
    let timing = format!("{case}.xumt");
    let text = fs::read_to_string(dir.join(&timing)).unwrap();
    let mut images = BTreeMap::new();
    if case == "masked_bank" {
        images.insert(
            "DATA".into(),
            fs::read_to_string(dir.join("table.hex")).unwrap(),
        );
    }
    Project::default()
        .build_with_images(
            &BTreeMap::from([(
                source.clone(),
                fs::read_to_string(dir.join(&source)).unwrap(),
            )]),
            &source,
            &Default::default(),
            &[(&timing, &text)],
            &images,
        )
        .unwrap()
}

// Retain one site record for each placed cell, including all physical pins.
// The only reindexing is internal to the timing graph: every load gets its
// own terminal, even if the database aliases it to the source conductor.
fn project_routes(
    device: &mut Device,
    graph: &Graph,
    circuit: &Circuit,
    physical: &Layout,
    corners: &BTreeMap<String, Corner>,
) -> (Graph, Layout, Value) {
    let mut bindings = json!({
        "schema":2, "sites":[], "modes":{}, "switches":[],
        "scenarios":{"source":"Peppercorn 1.15: selected sink paths in ps",
            "hold_scale_ps":1,"pulse_scale_ps":1,"corners":{}}
    });
    let mut timing_graph = Graph::default();
    let mut timing_layout = Layout {
        sites: (0..circuit.cells.len()).collect(),
        routes: Default::default(),
    };
    let mut sources = BTreeMap::new();
    for (i, cell) in circuit.cells.iter().enumerate() {
        let site = &mut device.sites[i];
        let ports: BTreeMap<_, _> = site.pins.keys().map(|pin| (pin, pin)).collect();
        bindings["sites"]
            .as_array_mut()
            .unwrap()
            .push(json!({"mode":site.name}));
        bindings["modes"][&site.name] = json!({"kind":cell.kind,"ports":ports,"timing":{}});
        for (pin, &net) in &cell.outputs {
            let wire = timing_graph.edges.len() as Wire;
            let original = site.pins.insert(pin.clone(), wire).unwrap();
            assert!(sources.insert(net, (i, pin, original, wire)).is_none());
            timing_layout.routes.insert(net, vec![]);
            timing_graph.edges.push(vec![]);
        }
    }
    let mut sinks = BTreeSet::new();
    let mut indices = BTreeMap::new();
    for &name in &CORNERS {
        let corner = &corners[name];
        assert_eq!(corner.cells.len(), circuit.cells.len());
        let delays = &mut bindings["scenarios"]["corners"][name];
        *delays = json!({"cells":{},"switches":{}});
        for (site, arcs) in device.sites.iter().zip(&corner.cells) {
            delays["cells"][&site.name] = arcs.clone();
        }
        let mut seen = BTreeSet::new();
        for route in &corner.routes {
            let pin = &route.to_pin;
            let key = (route.to, pin.as_str());
            let net = circuit.cells[route.to].inputs[pin];
            let (src, out, mut cursor, from) = sources[&net];
            assert_eq!((src, out), (route.from, &route.from_pin));
            assert!(seen.insert(key), "duplicate timing sink {key:?}");
            let label = format!("{}:{pin}", route.to);
            if name == CORNERS[0] {
                sinks.insert(key);
                let selected = &physical.routes[&net];
                for &(wire, index) in &route.hops {
                    assert_eq!(wire, cursor, "disconnected timing path to {label}");
                    assert!(
                        selected.contains(&(wire, index)),
                        "foreign switch on {label}"
                    );
                    cursor = graph.edges[wire as usize][index].to;
                }
                let to = timing_graph.edges.len() as Wire;
                let terminal = device.sites[route.to].pins.insert(pin.clone(), to).unwrap();
                assert_eq!(cursor, terminal, "wrong physical sink for {label}");
                let index = timing_graph.edges[from as usize].len();
                // There is deliberately no v1 propagation estimate here.
                // Each corner supplies its own range, or no entry at all.
                timing_graph.edges[from as usize].push(Edge {
                    to,
                    start: 0,
                    count: 0,
                    delay_ps: 0,
                    invert: false,
                });
                timing_graph.edges.push(vec![]);
                timing_layout
                    .routes
                    .get_mut(&net)
                    .unwrap()
                    .push((from, index));
                bindings["switches"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!({"name":label,"from":from,"index":index,"to":to}));
                indices.insert(key, &route.hops);
            } else {
                assert_eq!(indices[&key], &route.hops, "corner changed physical path");
            }
            assert!(
                !route.hops.is_empty() || route.ps.is_none(),
                "unmeasured shared wire"
            );
            if let Some(window) = route.ps {
                bindings["scenarios"]["corners"][name]["switches"][&label] = json!(window);
            }
        }
        assert_eq!(seen, sinks, "corner changed sink set");
    }
    assert_eq!(
        sinks.len(),
        circuit.cells.iter().map(|c| c.inputs.len()).sum::<usize>()
    );
    device.wires = timing_graph.edges.len() as Wire;
    (timing_graph, timing_layout, bindings)
}

#[derive(Default)]
struct Margin {
    worst: Option<i64>,
    missing: bool,
}

fn compare(report: &Value, name: &str, expected: &Corner) -> Value {
    let scenario = &report["scenarios"]["corners"][name];
    let mut observed = BTreeMap::<(usize, &str, &str), Margin>::new();
    let mut clock_checks = BTreeSet::new();
    let mut missing = BTreeMap::<&str, usize>::new();
    let mut gaps = BTreeSet::new();
    let mut pads = BTreeMap::new();
    for row in scenario["checks"].as_array().unwrap() {
        let check = row["check"].as_str().unwrap();
        let path = &row["path"];
        let absent = row["missing"].is_string();
        if absent {
            *missing.entry(check).or_default() += 1;
        }
        assert_eq!(row["slack_ps"].is_null(), absent);
        if check.starts_with("pulse_") {
            let index = path["clock_route"].as_u64().unwrap() as usize;
            let sink = report["routes"][index]["to"].as_u64().unwrap() as usize;
            let arrival = json!(expected.clock_insertions_ps[&sink]);
            assert_eq!(path["rise_ps"], arrival);
            assert_eq!(path["fall_ps"], arrival);
            assert!(absent && clock_checks.insert((sink, check)));
            if !expected.outputs.is_empty() {
                assert!(row["missing"]
                    .as_str()
                    .unwrap()
                    .starts_with("missing pulse requirement at "));
                assert!(path["minimum_ps"].is_null());
            }
        } else if path["class"] == "same_clock" {
            assert_eq!(row["clock"], "clk");
            let key = (
                path["to"].as_u64().unwrap() as usize,
                row["pin"].as_str().unwrap(),
                check,
            );
            let margin = observed.entry(key).or_default();
            if absent {
                margin.missing = true;
            } else {
                let slack = row["slack_ps"].as_str().unwrap().parse::<i64>().unwrap();
                margin.worst = Some(margin.worst.map_or(slack, |prior| prior.min(slack)));
            }
        } else if !expected.outputs.is_empty() {
            let class = path["class"].as_str().unwrap();
            let from = path["from"].as_u64().unwrap() as usize;
            let to = path["to"].as_u64().unwrap() as usize;
            assert_eq!(row["clock"], "clk");
            assert_eq!(row["launch_rising"], true);
            assert_eq!(row["capture_rising"], true);
            let external = match (class, check) {
                ("output", "hold") => "0",
                ("input" | "feedthrough", "hold") => "50",
                ("input" | "output", "setup") => "100",
                ("feedthrough", "setup") => "200",
                _ => panic!("unexpected check {row}"),
            };
            assert_eq!(path["external_ps"], external);
            assert_eq!(row["pin"], if class == "input" { "D" } else { "I" });
            if class == "output" {
                assert!(!absent);
                let slack = row["slack_ps"].as_str().unwrap().parse::<i64>().unwrap();
                assert!(pads.insert((to, check), (from, slack)).is_none());
            } else {
                let reason = row["missing"].as_str().unwrap();
                assert!(reason.starts_with("missing delay on route ") && !reason.contains(';'));
                assert!(gaps.insert((from, to, class, check)));
            }
        } else {
            assert!(absent, "unconstrained I/O received a margin: {row}");
        }
    }
    assert_eq!(clock_checks.len(), 2 * expected.clock_insertions_ps.len());
    let mut summary = json!({});
    let mut endpoints = Vec::new();
    for kind in ["setup", "hold"] {
        let mut gaps = 0;
        let mut values = Vec::new();
        for endpoint in &expected.internal {
            let key = (
                endpoint["to"].as_u64().unwrap() as usize,
                endpoint["to_pin"].as_str().unwrap(),
                kind,
            );
            let margin = observed
                .remove(&key)
                .unwrap_or_else(|| panic!("missing {name} {key:?}"));
            assert_eq!(
                json!(margin.worst),
                endpoint[format!("{kind}_ps")],
                "{name} {key:?}"
            );
            assert_eq!(
                json!(margin.missing),
                endpoint[format!("missing_{kind}")],
                "{name} {key:?}"
            );
            values.extend(margin.worst);
            gaps += usize::from(margin.missing);
            endpoints.push(json!({"to":key.0,"pin":key.1,"check":kind,
                "worst_ps":margin.worst,"missing":margin.missing}));
        }
        assert!(!values.is_empty());
        summary[kind] = json!({"known":values.len(),"missing":gaps,"negative":values.iter().filter(|&&ps|ps<0).count(),
            "worst_known_ps":values.iter().min()});
    }
    assert!(
        observed.is_empty(),
        "native timing found an unlisted endpoint"
    );
    let mut result = json!({"summary":summary,"internal":endpoints,"all_missing_checks":missing,
        "clock_checks":clock_checks.len(),"total_checks":scenario["checks"].as_array().unwrap().len()});
    if !expected.outputs.is_empty() {
        let mut outputs = Vec::new();
        for kind in ["setup", "hold"] {
            for endpoint in &expected.outputs {
                let to = endpoint["to"].as_u64().unwrap() as usize;
                let (from, actual) = pads.remove(&(to, kind)).unwrap();
                let field = format!("{kind}_ps");
                assert_eq!(endpoint[&field], actual, "{name} pad {to} {kind}");
                assert!(endpoint["paths"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|p| p["source"] == from && p[&field] == actual));
                outputs.push(json!({"from":from,"to":to,"check":kind,"worst_ps":actual}));
            }
            for (from, to, class) in &expected.missing_io {
                assert!(gaps.remove(&(*from, *to, class.as_str(), kind)));
            }
        }
        assert!(pads.is_empty() && gaps.is_empty());
        result["outputs"] = json!(outputs);
        result["missing_io"] = json!(expected.missing_io);
    }
    result
}

fn verify(device: &Device, graph: &Graph, root: &Path, run: &Value) -> Value {
    let case = run["case"].as_str().unwrap();
    let seed = run["seed"].as_u64().unwrap();
    let variant = run["variant"].as_str();
    let row = if let Some(variant) = variant {
        root.join(format!("{case}-2"))
            .join(seed.to_string())
            .join(variant)
    } else {
        root.join(case).join(seed.to_string())
    };
    let dir = if variant.is_some() {
        row.join("chip")
    } else {
        row.clone()
    };
    let receipt: Value =
        serde_json::from_slice(&fs::read(dir.join("report.json")).unwrap()).unwrap();
    for key in [
        "seed",
        "revision",
        "part",
        "package",
        "circuit_sha256",
        "layout_sha256",
        "image_sha256",
    ] {
        assert_eq!(
            receipt[key], run[key],
            "mismatched {case} seed {seed} {key}"
        );
    }
    assert_eq!(run["revision"], device.revision);
    assert_eq!(run["switches_sha256"], device.switches_sha256);
    assert_eq!(run["device_sha256"], receipt["data_sha256"]["device.json"]);
    let build = if let Some(variant) = variant {
        assert_eq!(
            receipt["config"],
            json!((variant == "hand").then_some("hand"))
        );
        assert_eq!(receipt["top"], case);
        system_build(&row.join("input"), case, variant)
    } else {
        build(&root.join(case).join("input"), case)
    };
    assert_eq!(build.timing_json(), receipt["constraints"]);
    let circuit: Circuit =
        serde_json::from_slice(&fs::read(dir.join("circuit.json")).unwrap()).unwrap();
    let layout: Layout =
        serde_json::from_slice(&fs::read(dir.join("layout.json")).unwrap()).unwrap();
    let pins = serde_json::from_value(receipt["pins"].clone()).unwrap();
    device.configure(graph, &circuit, &pins, &layout).unwrap();

    // Project timing only after the unmodified device and physical layout
    // are checked. No image or other product is emitted by this projection.
    let mut projected = device.clone();
    projected.sites = layout
        .sites
        .iter()
        .map(|&id| device.sites[id].clone())
        .collect();
    projected.timing = Default::default();
    assert_eq!(
        json!(projected.sites.iter().map(|s| &s.name).collect::<Vec<_>>()),
        run["sites"]
    );
    let corners: BTreeMap<String, Corner> = serde_json::from_value(run["corners"].clone()).unwrap();
    assert_eq!(corners.len(), CORNERS.len());
    let (branches, placement, mut bindings) =
        project_routes(&mut projected, graph, &circuit, &layout, &corners);
    let analyze = |data: &Value| {
        analyze_bound(
            &projected,
            &branches,
            &circuit,
            &placement,
            &build.timing,
            data,
        )
        .unwrap()
    };
    let report = analyze(&bindings);
    assert_eq!(report["scenarios"]["status"], "incomplete");
    assert_eq!(report["scenarios"]["reference"], "propagated_clock");
    let mut comparison = BTreeMap::new();
    for name in CORNERS {
        let corner = &corners[name];
        assert_eq!(
            corner.internal.len(),
            if case == "masked_bank" { 11 } else { 4 }
        );
        assert_eq!(corner.outputs.len(), if variant.is_some() { 5 } else { 0 });
        assert_eq!(
            corner.missing_io.len(),
            match case {
                "toll" => 12,
                "alarm" => 16,
                _ => 0,
            }
        );
        comparison.insert(name, compare(&report, name, corner));
    }

    // A missing hold requirement must lose the numeric margin in this
    // corner alone; the other corner must not supply a replacement.
    let corner = &corners["best_spd"];
    let measured = corner
        .internal
        .iter()
        .find(|r| r["hold_ps"].is_number())
        .unwrap();
    let sink = measured["to"].as_u64().unwrap() as usize;
    let pin = measured["to_pin"].as_str().unwrap();
    let site = &projected.sites[sink].name;
    let data = &mut bindings["scenarios"]["corners"]["best_spd"]["cells"][site];
    let removed = data["hold"].as_object_mut().unwrap().remove(pin).unwrap();
    let fault = analyze(&bindings);
    let faulty = &fault["scenarios"]["corners"];
    assert_eq!(
        faulty["worst_spd"],
        report["scenarios"]["corners"]["worst_spd"]
    );
    let holds: Vec<_> = faulty["best_spd"]["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|row| {
            row["check"] == "hold"
                && row["path"]["class"] == "same_clock"
                && row["path"]["to"] == sink
                && row["pin"] == pin
        })
        .collect();
    assert!(
        !holds.is_empty()
            && holds.iter().all(|row| row["slack_ps"].is_null()
                && row["missing"].as_str().unwrap().contains("missing hold"))
    );
    bindings["scenarios"]["corners"]["best_spd"]["cells"][site]["hold"][pin] = removed;
    assert_eq!(
        analyze(&bindings),
        report,
        "restoring the hold check did not restore timing"
    );
    let mut result = json!({"case":case,"seed":seed,"image_sha256":run["image_sha256"],
        "layout_sha256":run["layout_sha256"],"corners":comparison,
        "hold_fault":{"site":site,"pin":pin,"detected":true,"restored":true}});
    if let Some(variant) = variant {
        result["variant"] = json!(variant);
    }
    result
}

fn main() {
    let mut args = std::env::args().skip(1);
    let [data, root, coverage, output, revision]: [String; 5] = args
        .by_ref()
        .take(5)
        .collect::<Vec<_>>()
        .try_into()
        .unwrap();
    let systems = match args.next().as_deref() {
        Some("--systems") => true,
        None => false,
        _ => panic!("unexpected timing scope"),
    };
    assert!(args.next().is_none());
    let data = Path::new(&data);
    let (device, graph) = Device::read(
        &fs::read(data.join("device.json")).unwrap(),
        &fs::read(data.join("switches.bin")).unwrap(),
    )
    .unwrap();
    assert_eq!(device.part, "ccgm1a1");
    assert_eq!(device.package, "fbga324");
    let inputs: Value = serde_json::from_slice(&fs::read(coverage).unwrap()).unwrap();
    assert_eq!(inputs["family"], "gatemate");
    assert_eq!(inputs["revision"], revision);
    let mut needed = BTreeSet::new();
    if systems {
        assert_eq!(inputs["scope"], "systems195");
    }
    for seed in [1, 7, 41] {
        if systems {
            for case in ["toll", "alarm"] {
                for variant in ["default", "hand"] {
                    needed.insert((case, seed, Some(variant)));
                }
            }
        } else {
            for case in ["pulse_count", "masked_bank"] {
                needed.insert((case, seed, None));
            }
        }
    }
    let mut runs = Vec::new();
    for run in inputs["runs"].as_array().unwrap() {
        let key = (
            run["case"].as_str().unwrap(),
            run["seed"].as_u64().unwrap(),
            run["variant"].as_str(),
        );
        assert!(needed.remove(&key), "unexpected run {key:?}");
        println!("Checking propagated timing on {} seed {}", key.0, key.1);
        runs.push(verify(&device, &graph, Path::new(&root), run));
    }
    assert!(needed.is_empty(), "missing runs: {needed:?}");
    let evidence = json!({"entry":"xumi::fabric::timing::analyze_bound","revision":revision,
        "scope":"placed sink paths","part":device.part,"package":device.package,
        "device_revision":device.revision,"signoff":"not_verified","status":"incomplete","runs":runs});
    let mut file = fs::File::create_new(output).unwrap();
    writeln!(file, "{}", serde_json::to_string_pretty(&evidence).unwrap()).unwrap();
}
