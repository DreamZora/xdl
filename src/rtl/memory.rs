//! Emit one read and at most one independent write. Per-bit write enables
//! keep masked writes from introducing a second array read.
use super::{clocks::condition, ident, Rtl, Site};
use crate::ir::{Design, Edge, Id, Memory, ReadMode, ResetMode};
use crate::{Error, Result};
use std::fmt::Write;

pub(super) fn check(d: &Design) -> Result<()> {
    // Verilog integer loop counters and array indices are signed 32-bit.
    if let Some(m) = d
        .memories
        .iter()
        .find(|m| m.depth > i32::MAX as usize || m.width > i32::MAX as usize)
    {
        return Err(Error::new(
            m.at,
            "E_TARGET",
            format!(
                "{} exceeds RTL memory width or depth limit {}",
                m.name,
                i32::MAX
            ),
        ));
    }
    Ok(())
}

pub(super) fn pins(m: &Memory) -> impl Iterator<Item = (&'static str, Id)> + '_ {
    let w = m.write.as_ref();
    [
        ("ra", Some(m.read.address)),
        ("re", m.read.enable),
        ("wa", w.map(|w| w.address)),
        ("data", w.map(|w| w.data)),
        ("we", w.map(|w| w.enable)),
        ("mask", w.and_then(|w| w.mask)),
    ]
    .into_iter()
    .filter_map(|(pin, id)| id.map(|id| (pin, id)))
}

pub(super) fn registered_bypass(m: &Memory) -> bool {
    cfg!(feature = "experimental-ram-forwarding")
        && m.read.mode == ReadMode::New
        && m.write.as_ref().is_some_and(|w| w.mask.is_some())
}

impl Rtl {
    pub(super) fn declare_memory(&mut self, m: &Memory) {
        // Keep even a single-bit word indexable for a bit-masked write.
        write!(self.text, "    reg [{}:0] ", m.width - 1).unwrap();
        self.name(&m.name, || Site::Memory(m.name.clone()));
        write!(self.text, " [0:{}];", m.depth - 1).unwrap();
        self.end_line(m.at);
    }

    pub(super) fn memory(&mut self, d: &Design, m: &Memory) {
        let (array, result) = (ident(&m.name), ident(&m.read.name));
        let (width, depth) = (m.width, m.depth);
        let domain = &d.domains[&m.domain];
        let edge = match domain.edge {
            Edge::Rising => "posedge",
            Edge::Falling => "negedge",
            Edge::Both => unreachable!("checked memory edge"),
        };
        let clk = ident(&domain.clock);
        let (reset, active_high) = if domain.mode == ResetMode::AsyncSync {
            (Some(super::clocks::local_reset(&m.domain)), true)
        } else {
            (
                domain.reset.as_deref().map(|s| ident(s).into_owned()),
                domain.active_high,
            )
        };
        if let Some(words) = &m.initial {
            self.text.push_str("    initial begin");
            self.end_line(m.init_at.unwrap_or(m.at));
            for (address, word) in words.iter().enumerate() {
                writeln!(self.text, "        {array}[{address}] = {width}'h{word:x};").unwrap();
            }
            self.text.push_str("    end\n");
        }

        // Give each actual argument the checked width before reusing it
        // in address checks, bit selects and the read-after-write bypass.
        let storage = if m.write.is_some() { "ram" } else { "rom" };
        let p = format!("xumi${}${}$", m.name, storage);
        for (pin, id) in pins(m) {
            let node = &d.nodes[id];
            let bits = node.ty.width();
            write!(self.text, "    wire [{}:0] ", bits - 1).unwrap();
            self.name(&format!("{p}{pin}"), || Site::Generated(node.at, bits, pin));
            self.text.push_str(" = ");
            let start = self.text.len();
            self.expression(d, id);
            self.mark(start, || Site::MemoryPin(m.name.clone(), pin));
            self.text.push(';');
            self.end_line(node.at);
        }
        let read = &m.read;
        // A power of two fills the address space, except depth one which
        // still takes a one-bit address. Only size the bound when it fits.
        let bits = d.nodes[read.address].ty.width();
        let check = depth == 1 || !depth.is_power_of_two();
        // Expose an enabled out-of-range read as a synchronous clear.
        // Keep the inner bound as well for unknown addresses and enables.
        let clear_invalid = check
            && read.mode == ReadMode::New
            && m.write.as_ref().is_some_and(|w| w.mask.is_none());
        write!(self.text, "    wire [{}:0] ", width - 1).unwrap();
        self.name(&format!("{p}word"), || {
            Site::Generated(read.at, width, "word")
        });
        if check {
            write!(
                self.text,
                " = ({p}ra < {bits}'d{depth}) ? {array}[{p}ra] : {width}'d0;"
            )
            .unwrap();
        } else {
            write!(self.text, " = {array}[{p}ra];").unwrap();
        }
        self.end_line(read.at);
        if let Some(w) = &m.write {
            self.text.push_str("    wire ");
            self.name(&format!("{p}write"), || Site::Generated(w.at, 1, "write"));
            self.text.push_str(" = ");
            if let Some(pin) = &reset {
                let enabled = condition(pin, !active_high);
                write!(self.text, "{enabled} && ").unwrap();
            }
            write!(self.text, "{p}we").unwrap();
            if check {
                write!(self.text, " && ({p}wa < {bits}'d{depth})").unwrap();
            }
            self.text.push(';');
            self.end_line(w.at);
            // The release chain observes assertion via a nonblocking update.
            // Also sample the original pin directly on the write edge.
            let guard = if domain.mode == ResetMode::AsyncSync {
                let raw = ident(domain.reset.as_deref().expect("async_sync reset"));
                format!("{} && ", condition(&raw, !domain.active_high))
            } else {
                String::new()
            };
            if w.mask.is_some() {
                writeln!(self.text, "    integer {p}i;").unwrap();
            }
            write!(self.text, "    always @({edge} {clk}) begin").unwrap();
            self.end_line(w.at);
            if w.mask.is_some() {
                writeln!(
                    self.text,
                    "        for ({p}i = 0; {p}i < {width}; {p}i = {p}i + 1)"
                )
                .unwrap();
                writeln!(
                    self.text,
                    "            if ({guard}{p}write && {p}mask[{p}i])"
                )
                .unwrap();
                writeln!(
                    self.text,
                    "                {array}[{p}wa][{p}i] <= {p}data[{p}i];"
                )
                .unwrap();
            } else {
                writeln!(
                    self.text,
                    "        if ({guard}{p}write) {array}[{p}wa] <= {p}data;"
                )
                .unwrap();
            }
            self.text.push_str("    end\n");
        }
        if read.mode == ReadMode::Now {
            write!(self.text, "    assign {result} = {p}word;").unwrap();
            self.end_line(read.at);
            return;
        }
        if registered_bypass(m) {
            let active = reset.as_deref().map(|pin| condition(pin, active_high));
            self.forwarded_read(d, m, &p, &format!("{edge} {clk}"), active.as_deref());
            return;
        }
        if clear_invalid {
            self.text.push_str("    wire ");
            self.name(&format!("{p}hit"), || Site::Generated(read.at, 1, "hit"));
            write!(self.text, " = {p}write && {p}ra == {p}wa;").unwrap();
            self.end_line(read.at);
        }
        let reader = &d.domains[&read.domain];
        let clk = ident(&reader.clock);
        let edge = if reader.edge == Edge::Rising {
            "posedge"
        } else {
            "negedge"
        };
        let reset = reader.reset.as_deref().map(ident);
        let active_high = reader.active_high;
        write!(self.text, "    always @({edge} {clk}) begin").unwrap();
        self.end_line(read.at);
        if let Some(pin) = &reset {
            let active = condition(pin, active_high);
            writeln!(self.text, "        if ({active}) {result} <= {width}'d0;").unwrap();
            self.text.push_str("        else ");
        } else {
            self.text.push_str("        ");
        }
        if clear_invalid {
            // A valid write cannot hit a spare address. Preserve exactly
            // the old X behavior when the *write* address is unknown:
            // hit ^ hit is zero for every known hit and X otherwise.
            write!(
                self.text,
                "if ({p}re && {p}ra >= {bits}'d{depth}) {result} <= ({p}hit ^ {p}hit) ? {p}data : {width}'d0;"
            ).unwrap();
            self.end_line(read.at);
            self.text.push_str("        else ");
        }
        write!(self.text, "if ({p}re) {result} <= ").unwrap();
        if let Some(w) = m.write.as_ref().filter(|_| read.mode == ReadMode::New) {
            if clear_invalid {
                write!(self.text, "{p}hit ? ").unwrap();
            } else {
                write!(self.text, "({p}write && {p}ra == {p}wa) ? ").unwrap();
            }
            if w.mask.is_some() {
                write!(self.text, "(({p}data & {p}mask) | ({p}word & ~{p}mask)) : ").unwrap();
            } else {
                write!(self.text, "{p}data : ").unwrap();
            }
        }
        write!(self.text, "{p}word;").unwrap();
        self.end_line(read.at);
        self.text.push_str("    end\n");
    }

    // Capture the inputs of the original merge on exactly the same edge.
    // Only the old-word register reads the array, so a mapper can absorb it
    // into a synchronous RAM. A disabled read must freeze the entire tuple.
    fn forwarded_read(
        &mut self,
        d: &Design,
        m: &Memory,
        p: &str,
        event: &str,
        reset: Option<&str>,
    ) {
        let write = m.write.as_ref().expect("masked RAM write");
        let at = m.read.at;
        let width = m.width;
        let fields = [
            ("old_q", width, at),
            ("hit_q", 1, at),
            ("data_q", width, d.nodes[write.data].at),
            (
                "mask_q",
                width,
                d.nodes[write.mask.expect("masked write")].at,
            ),
        ];
        for (name, bits, origin) in fields {
            self.text.push_str("    reg ");
            self.width(bits);
            self.name(&format!("{p}{name}"), || {
                Site::Generated(origin, bits, name)
            });
            self.text.push(';');
            self.end_line(origin);
        }
        write!(self.text, "    always @({event}) begin").unwrap();
        self.end_line(at);
        if let Some(active) = reset {
            writeln!(self.text, "        if ({active}) begin").unwrap();
            for (name, bits, _) in fields {
                writeln!(self.text, "            {p}{name} <= {bits}'d0;").unwrap();
            }
            self.text.push_str("        end else ");
        } else {
            self.text.push_str("        ");
        }
        writeln!(self.text, "if ({p}re) begin").unwrap();
        writeln!(self.text, "            {p}old_q <= {p}word;").unwrap();
        writeln!(
            self.text,
            "            {p}hit_q <= {p}write && {p}ra == {p}wa;"
        )
        .unwrap();
        writeln!(self.text, "            {p}data_q <= {p}data;").unwrap();
        writeln!(self.text, "            {p}mask_q <= {p}mask;").unwrap();
        self.text.push_str("        end\n    end\n");
        // Retain the four-state bitwise merge, including unknown mask bits.
        write!(self.text, "    assign {} = {p}hit_q ? (({p}data_q & {p}mask_q) | ({p}old_q & ~{p}mask_q)) : {p}old_q;",
               ident(&m.read.name)).unwrap();
        self.end_line(at);
    }
}
