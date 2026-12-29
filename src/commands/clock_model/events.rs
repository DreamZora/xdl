//! Derive the independent timeline from burst counts, not simulated clocks.
//! Compare like events in order (simultaneous events race).
use super::{Model, Result};
use std::collections::BTreeMap;
type Events = BTreeMap<&'static str, Vec<Vec<u64>>>;

impl Model<'_> {
    pub(super) fn check_stimulus(&self) -> Result<()> {
        let sim = self.stimulus;
        if sim.reference_edges.len() < 2
            || sim.reference_edges.len() != sim.samples.len()
            || sim.gap_cycles == 0
            || self.spec.timeout_ps == 0
            || u64::from(self.spec.timeout_ps) >= self.source.period
        {
            return Err("E_STIMULUS: two or more bursts, a missing reference and a sub-cycle timeout required".into());
        }
        let mut cycles = 3u64;
        for (&count, samples) in sim.reference_edges.iter().zip(&sim.samples) {
            if count < self.spec.lock_edges {
                return Err(format!("E_STIMULUS: cannot lock after {count} edges"));
            }
            let required =
                u64::from(count - self.spec.lock_edges + 1) * u64::from(self.clock.multiply);
            if samples.len() as u64 != required
                || !samples.bytes().all(|b| matches!(b, b'0' | b'1'))
            {
                return Err(format!(
                    "E_SAMPLES: expected {required} binary receiver samples"
                ));
            }
            cycles = cycles
                .checked_add(u64::from(count) + u64::from(sim.gap_cycles))
                .ok_or("E_STIMULUS: too many cycles")?;
        }
        cycles
            .checked_mul(self.source.period)
            .ok_or("E_STIMULUS: time exceeds 64 bits in ps")?;
        Ok(())
    }

    pub(super) fn bench(&self) -> String {
        let period = self.source.period;
        let half = period / 2;
        let gap = self.stimulus.gap_cycles;
        let mut drive = String::new();
        for (i, n) in self.stimulus.reference_edges.iter().enumerate() {
            if i > 0 {
                drive.push_str(&format!("        repeat ({gap}) #{period};\n"));
            }
            drive.push_str(&format!(
                "        repeat ({n}) begin #{half} clk=1; #{half} clk=0; end\n"
            ));
        }
        format!(
            r#"`timescale 1ps/1ps
module ClockTest;
    reg clk=0, rst=1;
    wire fast, locked, q;
    ClockHarness dut(.{}(clk), .rst(rst), .fast(fast), .locked(locked), .q(q));
    initial begin
{drive}        repeat (5) #{half};
        $display("END %0d", $time);
        $finish(0);
    end
    initial forever begin
        @(posedge fast); #2 rst=0;
        @(negedge locked); rst=1;
    end
    always @(posedge clk) $display("REF %0d", $time);
    always @(locked) if ($time>0) $display("LOCK %0d %b", $time, locked);
    always @(posedge fast) begin
        $display("RISE %0d %b", $time, locked);
        #1 $display("SINK %0d %b", $time, q);
    end
    always @(negedge fast) if ($time>0) $display("FALL %0d", $time);
endmodule
"#,
            self.source.clock
        )
    }

    pub(super) fn verify_events(&self, trace: &str) -> Result<Events> {
        let mut actual: Events = ["REF", "LOCK", "RISE", "FALL", "SINK", "END"]
            .map(|k| (k, Vec::new()))
            .into();
        for row in trace.lines() {
            let mut columns = row.split_whitespace();
            let key = columns.next().unwrap_or_default();
            let bad = || format!("E_EVENT: unexpected row {row:?}");
            actual.get_mut(key).ok_or_else(bad)?.push(
                columns
                    .map(|n| n.parse::<u64>().map_err(|_| bad()))
                    .collect::<Result<_>>()?,
            );
        }
        let mut pos = BTreeMap::new();
        let mut sample = |name: &'static str, values: &[u64]| -> Result<()> {
            let i = pos.entry(name).or_insert(0usize);
            let got = actual[name].get(*i);
            *i += 1;
            if got.map(Vec::as_slice) != Some(values) {
                return Err(format!(
                    "E_EVENT {name} {i}: expected {values:?}, got {got:?}"
                ));
            }
            Ok(())
        };
        let (period, step) = (self.source.period, self.sink.period);
        let mut start = 0;
        let mut last = 0;
        for (&count, bits) in self
            .stimulus
            .reference_edges
            .iter()
            .zip(&self.stimulus.samples)
        {
            let first = start + period / 2;
            for i in 0..count {
                last = first + u64::from(i) * period;
                sample("REF", &[last])?;
            }
            let lock = first + u64::from(self.spec.lock_edges - 1) * period;
            sample("LOCK", &[lock, 1])?;
            sample(
                "LOCK",
                &[last + period + u64::from(self.spec.timeout_ps), 0],
            )?;
            for (i, bit) in bits.bytes().enumerate() {
                let rise = lock + i as u64 * step;
                sample("RISE", &[rise, 1])?;
                sample("FALL", &[rise + step / 2])?;
                sample("SINK", &[rise + 1, u64::from(bit - b'0')])?;
            }
            start += (u64::from(count) + u64::from(self.stimulus.gap_cycles)) * period;
        }
        sample("END", &[last + 3 * period])?;
        for (name, n) in pos {
            if let Some(row) = actual[name].get(n) {
                return Err(format!("E_EVENT {name} {}: unexpected {row:?}", n + 1));
            }
        }
        Ok(actual)
    }
}
