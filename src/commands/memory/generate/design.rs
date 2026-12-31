//! Decode the narrow address into row and lane *before* deciding which
//! physical bank owns a write. Each reader gets a separate read port.
use super::{Plan, Policy};
use std::fmt::Write;

fn bits(count: usize) -> usize {
    ((usize::BITS - (count - 1).leading_zeros()) as usize).max(1)
}

// The fast path is pure wiring. For irregular ratios, restoring division
// unrolls one compare/subtract per address bit, never a table per row.
fn decode(s: &mut String, pin: &str, count: usize, depth: usize, ratio: usize) {
    let a = bits(depth * ratio);
    let row = bits(depth);
    let lane = bits(ratio);
    writeln!(
        s,
        "
        for i in {count} {{
            let {pin}addr[i] = slice({pin}a, (i+1)*{a}-1, i*{a})
            let {pin}ok[i] = {pin}addr[i] <= {}",
        depth * ratio - 1
    )
    .unwrap();
    if ratio == 1 {
        writeln!(s, "            let {pin}row[i] = {pin}addr[i]").unwrap();
    } else if ratio.is_power_of_two() {
        writeln!(
            s,
            "            let {pin}lane[i] = slice({pin}addr[i], {}, 0)",
            lane - 1
        )
        .unwrap();
        if depth == 1 {
            writeln!(s, "            let {pin}row[i]: uint[1] = 0").unwrap();
        } else {
            writeln!(
                s,
                "            let {pin}row[i] = slice({pin}addr[i], {}, {lane})",
                a - 1
            )
            .unwrap();
        }
    } else {
        writeln!(
            s,
            "            // Unsigned quotient and remainder for {ratio} items per row.
            let remainder[i][0]: uint[{lane}] = 0
            for j in {a} {{
                let shifted[i][j] = cat(remainder[i][j], bit_at({pin}addr[i], {a}-1-j))
                let fit[i][j] = shifted[i][j] >= {ratio}
                let residue[i][j] = fit[i][j] ? shifted[i][j] -% {ratio} : shifted[i][j]
                let remainder[i][j+1] = slice(residue[i][j], {lane}-1, 0)
                if j == 0 {{
                    let quotient[i][j] = repeat(fit[i][j], 1)
                }} else {{
                    let quotient[i][j] = cat(quotient[i][j-1], fit[i][j])
                }}
            }}
            let {pin}lane[i] = remainder[i][{a}]
            let {pin}row[i] = slice(quotient[i][{a}-1], {row}-1, 0)"
        )
        .unwrap();
    }
    s.push_str("        }\n");
}

const PARALLEL: &str = "
        // Collision rejects both requests. Disjoint grains merge in place.
        let take[0] = request[0] & !overlap
        let take[1] = request[1] & !overlap
        let zero: uint[M] = 0
        let ones = zero -% 1
        for j in D {
            let clear[j] = (take[0] & (wrow[0] == j)) ? lanes[0] : 0
            let mark[j] = (take[1] & (wrow[1] == j)) ? lanes[1] : 0
            let updated[j] = (latest[j] & (clear[j] ^ ones)) | mark[j]
            if j == 0 {
                let joined[j] = updated[j]
            } else {
                let joined[j] = cat(updated[j], joined[j-1])
            }
        }
";

const ARBITRATE: &str = "
        // The other writer has priority after an accepted request.
        let take[1] = request[1] & (!request[0] | prefer_b)
        let take[0] = request[0] & !take[1]
        let accepted = take[0] | take[1]
        let chosen_addr = take[1] ? wrow[1] : wrow[0]
        let chosen_word = take[1] ? word[1] : word[0]
        let chosen_mask = take[1] ? bits_on[1] : bits_on[0]
";

const BANKED: &str = "
        // Both writers advance on distinct banks. Same bank uses one owner.
        let separate = bit_at(wrow[0], 0) ^ bit_at(wrow[1], 0)
        let take[0] = request[0] & (!request[1] | separate | !prefer_b)
        let take[1] = request[1] & (!request[0] | separate | prefer_b)
        for b in 2 {
            let from_a[b] = take[0] & (bit_at(wrow[0], 0) == b)
            let from_b[b] = take[1] & (bit_at(wrow[1], 0) == b)
            let accepted[b] = from_a[b] | from_b[b]
            let chosen_addr[b] = from_b[b] ? wrow[1] : wrow[0]
            let chosen_word[b] = from_b[b] ? word[1] : word[0]
            let chosen_mask[b] = from_b[b] ? bits_on[1] : bits_on[0]
        }
";

// A half of a non-power-of-two table may have a shorter address than
// its peer. A singleton still requires one input bit, always zero.
fn bank_addr(row: &str, depth: usize) -> String {
    if depth == 1 {
        "0".into()
    } else {
        format!("slice({row}, {}, 1)", bits(depth))
    }
}

pub(super) fn render(plan: &Plan, paired: bool) -> String {
    let (depth, width, readers, grain) = (plan.depth, plan.width(), plan.readers, plan.mask_grain);
    let (read, write) = (plan.read_width, plan.write_width);
    let (nr, nw) = (width / read, width / write);
    let parallel = plan.policy == Policy::Parallel;
    let banked = plan.policy == Policy::Banked;
    let writers = plan.writers;
    let wa = writers * bits(depth * nw);
    let ra = readers * bits(depth * nr);
    let addresses = if paired {
        format!("in addr: uint[{wa}] @local,")
    } else {
        format!("in ra: uint[{ra}] @local, in wa: uint[{wa}] @local,")
    };
    let mut s = format!(
        "// Generated by xumi memory. Port and lane zero occupy the low bits.
// Synchronous reset clears read results, not data or last-writer tags.
module {}(
    in clk: clock, in rst: bit @local,
    in re: uint[{readers}] @local, in we: uint[{writers}] @local,
    {addresses}
    in data: uint[{}] @local, in mask: uint[{}] @local,
    out grant: uint[{writers}] @local, out collision: bit @local, out q: uint[{}] @local
) {{
    const D = {depth}
    const W = {width}
    const G = {grain}
    const M = W / G
    const R = {readers}
    const WM = {write} / G
",
        plan.module,
        writers * write,
        writers * (write / grain),
        readers * read
    );
    if parallel {
        s.push_str("    array owners[D]: uint[M]\n");
    }
    if nr > 1 {
        writeln!(s, "    array slots[{nr}]: uint[{read}]").unwrap();
    }
    s.push_str(
        "    domain local = rising(clk) reset none\n    sync local {\n        reg valid: uint[R]\n",
    );
    if nr > 1 {
        writeln!(s, "        reg select_lane: uint[R * {}]", bits(nr)).unwrap();
    }
    if parallel {
        s.push_str("        reg latest: owners\n        reg tags: uint[R * M]\n");
    } else if writers == 2 {
        s.push_str("        reg prefer_b: bit\n");
        if banked {
            s.push_str("        reg odd_row: uint[R]\n");
        }
    }
    for w in 0..plan.banks() {
        let rows = if banked {
            plan.bank_depth(w).to_string()
        } else {
            "D".into()
        };
        for r in 0..readers {
            writeln!(s, "        ram bank_{w}_{r}: uint[W] depth {rows}").unwrap();
        }
    }
    if paired {
        s.push_str("        let wa = addr\n        let ra = addr\n");
    }
    decode(&mut s, "w", writers, depth, nw);
    decode(&mut s, "r", readers, depth, nr);
    writeln!(
        s,
        "
        for i in {writers} {{
            let word[i] = repeat(slice(data, (i+1)*{write}-1, i*{write}), {nw})
            let mask_in[i] = slice(mask, (i+1)*WM-1, i*WM)"
    )
    .unwrap();
    if nw == 1 {
        s.push_str("            let lanes[i] = mask_in[i]\n");
    } else {
        writeln!(
            s,
            "            for k in {nw} {{
                let active[i][k] = wlane[i] == k ? mask_in[i] : 0
                if k == 0 {{
                    let enabled[i][k] = active[i][k]
                }} else {{
                    let enabled[i][k] = cat(active[i][k], enabled[i][k-1])
                }}
            }}
            let lanes[i] = enabled[i][{nw}-1]"
        )
        .unwrap();
    }
    s.push_str(
        "            let request[i] = !rst & bit_at(we, i) & wok[i] & (mask_in[i] != 0)
            for k in M {
                let grain[i][k] = repeat(bit_at(lanes[i], k), G)
                if k == 0 {
                    let expanded[i][k] = grain[i][k]
                } else {
                    let expanded[i][k] = cat(grain[i][k], expanded[i][k-1])
                }
            }
            let bits_on[i] = expanded[i][M-1]
        }
",
    );
    if writers == 2 {
        s.push_str("        let overlap = request[0] & request[1] & (wrow[0] == wrow[1]) & ((lanes[0] & lanes[1]) != 0)\n");
    }
    s.push_str(match plan.policy {
        Policy::Parallel => PARALLEL,
        Policy::Arbitrate => ARBITRATE,
        Policy::Banked => BANKED,
        Policy::Single | Policy::Replicate => "",
    });
    s.push_str(
        "
        for i in R {
            let fetch[i] = !rst & bit_at(re, i) & rok[i]
            let active_read[i] = bit_at(re, i) ? fetch[i] : bit_at(valid, i)
            let enable[i] = repeat(active_read[i], 1)
        }
",
    );
    if parallel {
        s.push_str(
            "        for i in R {
            let prior[i] = slice(tags, (i+1)*M-1, i*M)
            let tag[i] = fetch[i] ? latest[rrow[i]] : prior[i]
        }
",
        );
    }
    if banked {
        s.push_str(
            "        for i in R {
            let odd[i] = bit_at(rrow[i], 0)
            let bank_pick[i] = repeat(fetch[i] ? odd[i] : bit_at(odd_row, i), 1)
        }
",
        );
    }
    let lane = bits(nr);
    if nr > 1 {
        writeln!(
            s,
            "        for i in R {{
            let selected[i] = slice(select_lane, (i+1)*{lane}-1, i*{lane})
            let pick[i] = fetch[i] ? rlane[i] : selected[i]
        }}"
        )
        .unwrap();
    }
    let mut updates = String::new();
    for r in 0..readers {
        writeln!(
            s,
            "\n        // Read port {r}: old data, sampled ownership and lane."
        )
        .unwrap();
        for w in 0..plan.banks() {
            if banked {
                let rows = plan.bank_depth(w);
                let rd = bank_addr(&format!("rrow[{r}]"), rows);
                let wr = bank_addr(&format!("chosen_addr[{w}]"), rows);
                writeln!(s, "        port view_{w}_{r} = read_old(bank_{w}_{r}, {rd}, fetch[{r}] & (odd[{r}] == {w}))").unwrap();
                writeln!(updates, "        write bank_{w}_{r}({wr}, chosen_word[{w}], accepted[{w}], chosen_mask[{w}])").unwrap();
                continue;
            }
            writeln!(
                s,
                "        port view_{w}_{r} = read_old(bank_{w}_{r}, rrow[{r}], fetch[{r}])"
            )
            .unwrap();
            if parallel {
                writeln!(
                    updates,
                    "        write bank_{w}_{r}(wrow[{w}], word[{w}], take[{w}], bits_on[{w}])"
                )
                .unwrap();
            } else if writers == 1 {
                writeln!(
                    updates,
                    "        write bank_{w}_{r}(wrow[0], word[0], request[0], bits_on[0])"
                )
                .unwrap();
            } else {
                writeln!(
                    updates,
                    "        write bank_{w}_{r}(chosen_addr, chosen_word, accepted, chosen_mask)"
                )
                .unwrap();
            }
        }
        if parallel {
            writeln!(
                s,
                "        for k in M {{
            let part_{r}[k] = bit_at(prior[{r}], k) ?
                slice(view_1_{r}, (k+1)*G-1, k*G) : slice(view_0_{r}, (k+1)*G-1, k*G)
            if k == 0 {{
                let out_{r}[k] = part_{r}[k]
            }} else {{
                let out_{r}[k] = cat(part_{r}[k], out_{r}[k-1])
            }}
        }}
        let full_{r} = out_{r}[M-1]"
            )
            .unwrap();
        } else if banked {
            writeln!(
                s,
                "        let full_{r} = bit_at(odd_row, {r}) ? view_1_{r} : view_0_{r}"
            )
            .unwrap();
        } else {
            writeln!(s, "        let full_{r} = view_0_{r}").unwrap();
        }
        if nr > 1 {
            writeln!(
                s,
                "        let groups_{r} = slots(full_{r})
        let result[{r}] = bit_at(valid, {r}) ? groups_{r}[selected[{r}]] : 0"
            )
            .unwrap();
        } else {
            writeln!(
                s,
                "        let result[{r}] = bit_at(valid, {r}) ? full_{r} : 0"
            )
            .unwrap();
        }
    }
    s.push('\n');
    updates.push_str(match plan.policy {
        Policy::Parallel => "        next latest = owners(joined[D-1])\n",
        Policy::Arbitrate => {
            "        next prefer_b = rst ? 0 : (take[0] ? 1 : (take[1] ? 0 : prefer_b))\n"
        }
        Policy::Banked => {
            "        next prefer_b = rst ? 0 : ((take[0] ^ take[1]) ? take[0] : prefer_b)\n"
        }
        Policy::Single | Policy::Replicate => "",
    });
    for (base, output) in [
        ("enable", "next valid = rst ? 0 : enable_bus[R-1]"),
        ("tag", "next tags = tag_bus[R-1]"),
        ("pick", "next select_lane = pick_bus[R-1]"),
        ("bank_pick", "next odd_row = bank_pick_bus[R-1]"),
        ("result", "drive q = result_bus[R-1]"),
    ] {
        if base == "tag" && !parallel || base == "pick" && nr == 1 || base == "bank_pick" && !banked
        {
            continue;
        }
        writeln!(
            s,
            "        for i in R {{
            if i == 0 {{
                let {base}_bus[i] = {base}[i]
            }} else {{
                let {base}_bus[i] = cat({base}[i], {base}_bus[i-1])
            }}
        }}"
        )
        .unwrap();
        writeln!(updates, "        {output}").unwrap();
    }
    s.push_str(&updates);
    if writers == 1 {
        s.push_str("        drive grant = repeat(request[0], 1)\n        drive collision = 0\n");
    } else {
        s.push_str(
            "        drive grant = cat(take[1], take[0])\n        drive collision = overlap\n",
        );
    }
    s.push_str("    }\n}\n");
    s
}
