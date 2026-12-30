//! Cross-check the mapped top against the elaboration of the actual models.
//! A declaration marked blackbox in a synthesis library is not itself a
//! simulation model; it is the *elaborated* hierarchy that must be complete.
use super::{command, Profile};
use crate::commands::replay::netlist::Netlist;
use num_bigint::BigUint;
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::fs;
use std::path::Path;

impl Profile {
    fn address_bits(&self) -> usize {
        (usize::BITS - (self.depth - 1).leading_zeros()).max(1) as usize
    }

    fn inventory(
        &self,
        netlist: &Netlist,
        expanded: bool,
    ) -> Result<BTreeMap<String, usize>, String> {
        let top = netlist.module(&self.top)?;
        let pins = [
            ("clk", "input", 1),
            ("rst", "input", 1),
            ("re", "input", 2),
            ("we", "input", 2),
            ("addr", "input", 2 * self.address_bits()),
            ("data", "input", 2 * self.width),
            ("mask", "input", 2 * self.width / self.mask_grain),
            ("q", "output", 2 * self.width),
            ("grant", "output", 2),
            ("collision", "output", 1),
        ];
        if top.ports.len() != pins.len() {
            return Err("paired macro port count mismatch".into());
        }
        for (name, direction, width) in pins {
            if !top.ports.get(name).is_some_and(|p| {
                p.direction == direction && p.bits.len() == width && p.upto == 0 && p.offset == 0
            }) {
                return Err(format!("macro expected {direction} {name} [{width}]"));
            }
        }
        let mut counts = BTreeMap::new();
        for cell in top.cells.values() {
            let kind = if expanded {
                let body = netlist.module(&cell.kind)?;
                body.attributes.get("hdlname").unwrap_or(&cell.kind)
            } else {
                &cell.kind
            };
            *counts.entry(kind.clone()).or_default() += 1;
        }
        if counts.get(&self.cell) != Some(&1) {
            return Err(format!(
                "expected one mapped {} cell, got {counts:?}",
                self.cell
            ));
        }
        Ok(counts)
    }
}

pub(super) fn inspect(
    profile: &Profile,
    mapped: &[u8],
    expanded: &[u8],
) -> Result<BTreeMap<String, usize>, String> {
    let counts = profile.inventory(&Netlist::parse(mapped)?, false)?;
    let netlist = Netlist::parse(expanded)?;
    let mut pending = vec![&profile.top];
    let mut seen = BTreeSet::new();
    while let Some(name) = pending.pop() {
        if !seen.insert(name) {
            continue;
        }
        let m = netlist.module(name)?;
        for attr in ["blackbox", "whitebox"] {
            if m.attributes
                .get(attr)
                .is_some_and(|bits| bits.bytes().any(|b| b != b'0'))
            {
                return Err(format!("incomplete model: {name} is a {attr}"));
            }
        }
        pending.extend(
            m.cells
                .values()
                .map(|c| &c.kind)
                .filter(|name| netlist.modules.contains_key(*name)),
        );
    }
    if counts != profile.inventory(&netlist, true)? {
        return Err("elaborated cell inventory differs from mapping".into());
    }
    Ok(counts)
}

fn hex(row: &Value, name: &str) -> Result<String, String> {
    let text = row[name].to_string();
    BigUint::parse_bytes(text.as_bytes(), 10)
        .map(|v| v.to_str_radix(16))
        .ok_or_else(|| format!("macro replay needs known {name}, got {text}"))
}

pub(super) fn replay(
    profile: &Profile,
    work: &Path,
    events: &[Value],
    iverilog: &Path,
    vvp: &Path,
) -> Result<usize, String> {
    if events.len() < 4 || !events.len().is_multiple_of(2) {
        return Err("macro replay requires a reset and at least one more edge".into());
    }
    let mut rows = String::new();
    for (i, event) in events.iter().enumerate() {
        for name in ["clk", "rst", "re", "we", "addr", "data", "mask"] {
            write!(rows, "{} ", hex(&event["inputs"], name)?).unwrap();
        }
        if i == 0 {
            // Cold outputs may differ before the first synchronous reset.
            rows.push_str("0 0 0\n");
        } else {
            for name in ["grant", "collision", "q"] {
                write!(rows, "{} ", hex(&event["expect"], name)?).unwrap();
            }
            rows.push('\n');
        }
    }
    fs::write(work.join("rows.hex"), rows).map_err(|e| e.to_string())?;
    let top = &profile.top;
    let count = events.len();
    let bench = format!(
        r#"`timescale 1ns/1ps
module replay;
    reg clk=0, next_clk, rst;
    reg [1:0] re, we, want_grant;
    reg [{addr}:0] addr;
    reg [{data}:0] data, want_q;
    reg [{mask}:0] mask;
    reg want_collision;
    wire [{data}:0] q;
    wire [1:0] grant;
    wire collision;
    {top} dut(.*);
    integer i, f;
    initial begin
        f=$fopen("rows.hex", "r");
        for(i=0;i<{count};i=i+1) begin
            if ($fscanf(f,"%h %h %h %h %h %h %h %h %h %h",next_clk,rst,re,we,addr,data,mask,want_grant,want_collision,want_q)!=10)
                $fatal(1,"invalid macro event %0d",i+1);
            #4; clk=next_clk; #4;
            if (i>0 && {{grant,collision,q}} !== {{want_grant,want_collision,want_q}})
                $fatal(1,"macro event %0d expected grant,collision,q=%h,%b,%h got %h,%b,%h",i+1,want_grant,want_collision,want_q,grant,collision,q);
        end
        $fclose(f);
        $display("checked %0d",i-1);
        $finish;
    end
endmodule
"#,
        addr = 2 * profile.address_bits() - 1,
        data = 2 * profile.width - 1,
        mask = 2 * profile.width / profile.mask_grain - 1
    );
    fs::write(work.join("replay.sv"), bench).map_err(|e| e.to_string())?;
    command(
        work,
        iverilog,
        &[
            "-g2012",
            "-s",
            "replay",
            "-o",
            "test.vvp",
            "mapped.v",
            "models.v",
            "replay.sv",
        ],
    )?;
    let output = command(work, vvp, &["-N", "test.vvp"])?;
    let checked = count - 1;
    if !String::from_utf8_lossy(&output.stdout)
        .lines()
        .any(|line| line == format!("checked {checked}"))
    {
        return Err("incomplete macro replay".into());
    }
    Ok(checked)
}
