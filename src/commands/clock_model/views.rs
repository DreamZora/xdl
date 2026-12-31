//! Generate the pin-only and functional wrappers from one wiring description.
use super::{json, Model, Result, Value};
use std::collections::BTreeMap;

impl Model<'_> {
    fn endpoints(&self) -> BTreeMap<String, String> {
        let root = &self.source.clock;
        let inst = &self.clock.instance;
        [
            (format!("original/{root}"), root.clone()),
            (format!("{inst}/{}", self.spec.source_pin), root.clone()),
            (format!("{inst}/{}", self.spec.output_pin), "fast".into()),
            (format!("sink/{}", self.sink.clock), "fast".into()),
        ]
        .into()
    }

    pub(super) fn pair(&self) -> Value {
        json!({
            "primary":{"port":self.source.clock,"period_ps":self.source.period,"source":self.source.timing["clocks"][0]["sources"]},
            "generated":{"pin":format!("{}/{}",self.clock.instance,self.spec.output_pin),"period_ps":self.sink.period,
                "multiply":self.clock.multiply,"phase_deg":self.clock.phase_deg,"master":self.source.clock,
                "sink":format!("sink/{}",self.sink.clock),"requirement":self.sink.timing["clocks"][0]["sources"]}
        })
    }

    fn wrapper(&self, pins_only: bool) -> String {
        let s = self.spec;
        let params = if pins_only {
            String::new()
        } else {
            format!(
                " #(.{}({}), .{}({}))",
                s.period_parameter, self.source.period, s.multiply_parameter, self.clock.multiply
            )
        };
        let root = &self.source.clock;
        format!(
            "module ClockHarness(input {root}, input rst, output fast, output locked, output q);
    {} original({});
    {}{params} {}(.{}({root}), .{}(fast), .{}(locked));
    {} sink({});
endmodule
",
            self.source.name,
            self.source.connections.join(", "),
            s.cell,
            self.clock.instance,
            s.source_pin,
            s.output_pin,
            s.lock_pin,
            self.sink.name,
            self.sink.connections.join(", ")
        )
    }

    fn liberty(&self) -> String {
        let s = self.spec;
        let primitive = [
            (s.source_pin.clone(), "input".into()),
            (s.output_pin.clone(), "output".into()),
            (s.lock_pin.clone(), "output".into()),
        ]
        .into();
        let mut text = String::from("library (pin_view) {\n  time_unit : \"1ns\";\n");
        for edge in ["rise", "fall"] {
            for (kind, value) in [
                ("input", 50),
                ("output", 50),
                ("slew_lower", 20),
                ("slew_upper", 80),
            ] {
                text.push_str(&format!("  {kind}_threshold_pct_{edge} : {value};\n"));
            }
        }
        for (cell, pins) in [
            (&s.cell, &primitive),
            (&self.source.name, &self.source.pins),
            (&self.sink.name, &self.sink.pins),
        ] {
            text.push_str(&format!("  cell ({cell}) {{\n"));
            for (pin, direction) in pins {
                text.push_str(&format!("    pin ({pin}) {{ direction : {direction}; }}\n"));
            }
            text.push_str("  }\n");
        }
        text.push_str("}\n");
        text
    }

    fn sta(&self) -> String {
        let mut script = String::from(
            "cd $::env(XUMI_TASK_CLOCK)\nread_liberty pins.lib\nread_verilog pins.v\n\
             link_design ClockHarness\nsource clocks.sdc\n",
        );
        for pin in self.endpoints().keys() {
            script.push_str(&format!(
                "puts \"WIRE {pin} [get_full_name [get_nets -of_objects [get_pins {pin}]]]\"\n"
            ));
        }
        script.push_str("report_clock_properties\nwrite_sdc -no_timestamp actual.sdc\n");
        script
    }

    pub(super) fn assets(&self) -> BTreeMap<&'static str, String> {
        let root = &self.source.clock;
        let target = format!("{}/{}", self.clock.instance, self.spec.output_pin);
        let period = self.source.period as f64 / 1000.0;
        let multiplier = self.clock.multiply;
        let sdc = format!(
            "create_clock -name main -period {period} [get_ports {root}]\n\
             create_generated_clock -name derived -source [get_ports {root}] \
             -multiply_by {multiplier} [get_pins {target}]\n"
        );
        let design = json!({
            "pair": self.pair(),
            "source": {"signature": self.source.signature, "files": self.source.files, "timing": self.source.timing},
            "sink": {"signature": self.sink.signature, "files": self.sink.files, "timing": self.sink.timing}
        });
        [
            ("source.v", self.source.rtl.clone()),
            ("sink.v", self.sink.rtl.clone()),
            ("wrapper.v", self.wrapper(false)),
            ("pins.v", self.wrapper(true)),
            ("pins.lib", self.liberty()),
            ("clocks.sdc", sdc),
            ("clocks.tcl", self.sta()),
            ("test.sv", self.bench()),
            ("design.json", design.to_string()),
        ]
        .into()
    }

    pub(super) fn verify_clocks(&self, log: &str, sdc: &str) -> Result<Value> {
        let endpoints = self.endpoints();
        let mut lines = log.lines().filter(|s| !s.trim().is_empty());
        for (pin, wire) in &endpoints {
            let row = lines.next().unwrap_or_default();
            if row != format!("WIRE {pin} {wire}") {
                return Err(format!(
                    "E_PIN_BINDING: expected {pin} on {wire}, got {row:?}"
                ));
            }
        }
        let root = &self.source.clock;
        let period = self.source.period as f64 / 1000.0;
        let leaf = self.sink.period as f64 / 1000.0;
        if lines
            .next()
            .map(|s| s.split_whitespace().collect::<Vec<_>>())
            != Some(vec!["Clock", "Period", "Waveform"])
            || !lines.next().is_some_and(|s| s.bytes().all(|c| c == b'-'))
        {
            return Err("E_CLOCK_REPORT: missing OpenSTA clock table".into());
        }
        let report: Vec<_> = lines
            .map(|s| s.split_whitespace().collect::<Vec<_>>())
            .collect();
        let expected = [
            vec![
                "main".to_string(),
                format!("{period:.2}"),
                "0.00".to_string(),
                format!("{:.2}", period / 2.0),
            ],
            vec![
                "derived".to_string(),
                format!("{leaf:.2}"),
                "0.00".to_string(),
                format!("{:.2}", leaf / 2.0),
                "(generated)".to_string(),
            ],
        ];
        if report != expected {
            return Err(format!(
                "E_CLOCK_REPORT: expected {expected:?}, got {report:?}"
            ));
        }
        let readback: Vec<_> = sdc
            .lines()
            .map(str::trim)
            .filter(|line| {
                !line.is_empty() && !line.starts_with('#') && *line != "current_design ClockHarness"
            })
            .collect();
        let commands = [
            format!("create_clock -name main -period {period:.4} -waveform {{0.0000 {:.4}}} [get_ports {{{root}}}]",period/2.0),
            format!("create_generated_clock -name derived -source [get_ports {{{root}}}] -multiply_by {} [get_pins {{{}/{}}}]",self.clock.multiply,self.clock.instance,self.spec.output_pin),
        ];
        if readback != commands {
            return Err(format!(
                "E_CLOCK_BINDING: expected {commands:?}, got {readback:?}"
            ));
        }
        Ok(
            json!({"view":"pin_only","report":report,"readback":readback,"path_analysis":"not_run","endpoints":endpoints}),
        )
    }
}
