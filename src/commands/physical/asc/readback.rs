//! ASC readback on the actual nextpnr routing graph. The target data describes
//! the BELs, pin names and bit order; we do not reconstruct wires from tiles.
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Tables {
    devices: BTreeMap<String, Device>,
    logic: Logic,
    ram: Ram,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Device {
    asc: String,
    tiles: [usize; 3],
    ram_on: bool,
    ram_clocks: [String; 2],
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Logic {
    cell: String,
    bel_prefix: String,
    inputs: [String; 4],
    wire_prefix: String,
    pin_prefix: String,
    mux_suffix: String,
    column: usize,
    lut: String,
    lut_bits: [usize; 16],
    flags: BTreeMap<String, usize>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ram {
    cell: String,
    bel: String,
    init_prefix: String,
    clock_bit: [usize; 2],
    power_bit: [usize; 2],
    mode_column: usize,
    modes: BTreeMap<String, [usize; 2]>,
}

#[derive(Deserialize)]
#[serde(try_from = "Tables")]
pub(super) struct Layout(Tables);

impl TryFrom<Tables> for Layout {
    type Error = String;

    fn try_from(tables: Tables) -> Result<Self, String> {
        let Tables {
            devices,
            logic,
            ram,
        } = &tables;
        let offsets: BTreeSet<_> = logic
            .lut_bits
            .iter()
            .chain(logic.flags.values())
            .copied()
            .collect();
        if devices.is_empty()
            || [ram.clock_bit, ram.power_bit]
                .iter()
                .any(|&[row, col]| row >= 16 || col >= 42)
            || ram.mode_column >= 42
            || ram.modes.len() != 2
            || ram.modes.values().flatten().any(|&row| row >= 16)
            || offsets != (0..20).collect()
            || logic.flags.len() != 4
            || logic.column > 44
            || logic.cell == ram.cell
        {
            return Err("invalid tile layout".into());
        }
        Ok(Self(tables))
    }
}

type Tiles<'a> = BTreeMap<(&'a str, u16, u16), Vec<&'a str>>;

fn tiles<'a>(asc: &'a str, part: &Device) -> Result<Tiles<'a>, String> {
    let mut sections = Tiles::new();
    let mut device = None;
    let mut lines = asc.lines();
    while let Some(line) = lines.next() {
        let tokens: Vec<_> = line.split_whitespace().collect();
        match tokens.as_slice() {
            [] | [".comment" | ".sym", ..] => continue,
            [".device", name] if device.is_none() => device = Some(*name),
            &[kind, x, y] => {
                let width = match kind {
                    ".io_tile" => 18,
                    ".logic_tile" => 54,
                    ".ramb_tile" | ".ramt_tile" => 42,
                    ".ram_data" => 64,
                    _ => return Err(format!("unsupported ASC section {line}")),
                };
                let coord = |s: &str| s.parse().map_err(|_| format!("bad ASC coordinate: {line}"));
                let key = (kind, coord(x)?, coord(y)?);
                let rows: Vec<_> = lines.by_ref().take(16).collect();
                if rows.len() != 16
                    || rows.iter().any(|row| {
                        row.len() != width
                            || !row.bytes().all(|b| {
                                if kind == ".ram_data" {
                                    b.is_ascii_hexdigit()
                                } else {
                                    matches!(b, b'0' | b'1')
                                }
                            })
                    })
                    || sections.insert(key, rows).is_some()
                {
                    return Err(format!("invalid or duplicate ASC tile {line}"));
                }
            }
            _ => return Err(format!("invalid ASC line {line}")),
        }
    }
    let count = |kind| sections.keys().filter(|k| k.0 == kind).count();
    if device != Some(&part.asc)
        || [count(".io_tile"), count(".logic_tile"), count(".ramb_tile")] != part.tiles
        || count(".ramt_tile") != part.tiles[2]
    {
        return Err(format!(
            "ASC device or tile count differs from {}",
            part.asc
        ));
    }
    Ok(sections)
}

// The packer omits uninitialized RAM sections; the unpacker expands all
// physical blocks. Nothing else (including routing and I/O bits) may drift.
fn check_tiles(original: &Tiles, unpacked: &Tiles) -> Result<(), String> {
    for (key, rows) in original {
        if unpacked.get(key) != Some(rows) {
            return Err(format!("bitstream changed tile {key:?}"));
        }
    }
    for (&key, rows) in unpacked {
        if !original.contains_key(&key)
            && (key.0 != ".ram_data"
                || !original.contains_key(&(".ramb_tile", key.1, key.2))
                || rows.iter().any(|r| r.bytes().any(|b| b != b'0')))
        {
            return Err(format!("unexpected tile in bitstream {key:?}"));
        }
    }
    Ok(())
}

type Routes = BTreeMap<(u64, String), String>;

fn routes(nets: &Value, mux: &str) -> Result<Routes, String> {
    let mut routes = Routes::new();
    for net in nets.as_object().ok_or("missing physical nets")?.values() {
        let Some(paths) = net["attributes"]["ROUTING"].as_str() else {
            continue;
        };
        let bit = net["bits"][0].as_u64().ok_or("missing physical bit")?;
        let mut fields = paths.trim().split_terminator(';');
        while let Some(wire) = fields.next() {
            let pip = fields.next().ok_or("missing routing pip")?;
            fields.next().ok_or("missing routing strength")?;
            if wire.ends_with(mux) && routes.insert((bit, wire.into()), pip.into()).is_some() {
                return Err(format!("ambiguous routing for {wire}"));
            }
        }
    }
    Ok(routes)
}

fn replace(cell: &mut Value, name: &str, decoded: String) -> Result<(), String> {
    let param = cell
        .get_mut("parameters")
        .and_then(|p| p.get_mut(name))
        .ok_or_else(|| format!("missing routed {name}"))?;
    if *param != decoded {
        return Err(format!("routed {name} differs from bitstream"));
    }
    *param = Value::String(decoded);
    Ok(())
}

impl Logic {
    // nextpnr permutes LUT inputs. Resolve the actual mux pips on this
    // cell's nets instead of guessing a permutation from the truth table.
    fn restore(
        &self,
        cell: &mut Value,
        rows: &[&str],
        site: (u16, u16, usize),
        routing: &Routes,
    ) -> Result<(), String> {
        let (x, y, slot) = site;
        let pair = &rows[2 * slot..2 * slot + 2];
        let bit = |n: usize| pair[n / 10].as_bytes()[self.column + n % 10] as char;
        for (key, &offset) in &self.flags {
            replace(cell, key, bit(offset).to_string())?;
        }
        let mut pins = [0; 4];
        let mut connected = 0;
        let prefix = format!("{}{slot}{}", self.wire_prefix, self.pin_prefix);
        for (i, input) in self.inputs.iter().enumerate() {
            let bits = cell["connections"][input]
                .as_array()
                .ok_or("missing LUT pin")?;
            if bits.is_empty() {
                continue;
            }
            let net = bits[0].as_u64().ok_or("invalid LUT net")?;
            let suffix = format!("{prefix}{i}{}", self.mux_suffix);
            let wire = format!("X{x}/Y{y}/{suffix}");
            let physical = routing
                .get(&(net, wire.clone()))
                .and_then(|pip| pip.strip_suffix(&format!(".->.{x}.{y}.{suffix}")))
                .and_then(|src| src.strip_prefix(&format!("X{x}/Y{y}/{x}.{y}.{prefix}")))
                .and_then(|s| s.parse::<usize>().ok())
                .filter(|&p| p < pins.len())
                .ok_or_else(|| format!("missing physical LUT input for {wire}"))?;
            if pins.contains(&(1 << physical)) {
                return Err(format!("duplicate physical LUT input for {wire}"));
            }
            pins[i] = 1 << physical;
            connected |= 1 << i;
        }
        // Keep all 16 decoded bits. Assign open inputs the remaining
        // positions in order: they are pulled low so only the reachable
        // entries must match the original truth table.
        let wired = pins;
        let spare = (0..4).map(|i| 1 << i).filter(|p| !wired.contains(p));
        for (pin, value) in pins.iter_mut().filter(|p| **p == 0).zip(spare) {
            *pin = value;
        }
        let old = cell["parameters"][&self.lut]
            .as_str()
            .filter(|s| s.len() == 16)
            .ok_or("invalid routed LUT")?;
        let mut decoded = String::new();
        for address in (0..16).rev() {
            let physical = pins
                .iter()
                .enumerate()
                .filter(|(i, _)| address & (1 << i) != 0)
                .fold(0, |a, (_, p)| a | p);
            let value = bit(self.lut_bits[physical]);
            if address & !connected == 0 && old.as_bytes()[15 - address] != value as u8 {
                return Err(format!(
                    "routed LUT address {address} differs from bitstream"
                ));
            }
            decoded.push(value);
        }
        cell["parameters"][&self.lut] = Value::String(decoded);
        Ok(())
    }
}

impl Ram {
    fn restore(
        &self,
        cell: &mut Value,
        tiles: &Tiles,
        x: u16,
        y: u16,
        part: &Device,
    ) -> Result<(), String> {
        let bot = tiles
            .get(&(".ramb_tile", x, y))
            .ok_or("missing RAM bottom")?;
        let top = tiles
            .get(&(".ramt_tile", x, y.checked_add(1).ok_or("invalid RAM site")?))
            .ok_or("missing RAM top")?;
        let [row, col] = self.clock_bit;
        for (key, tile) in part.ram_clocks.iter().zip([bot, top]) {
            replace(cell, key, tile[row][col..=col].to_owned())?;
        }
        for (key, rows) in &self.modes {
            let mut bits = String::new();
            for &row in rows {
                bits.push(top[row].as_bytes()[self.mode_column] as char);
            }
            replace(cell, key, bits)?;
        }
        let data = tiles
            .get(&(".ram_data", x, y))
            .ok_or("missing RAM contents")?;
        for (i, line) in data.iter().enumerate() {
            let word = num_bigint::BigUint::parse_bytes(line.as_bytes(), 16)
                .ok_or("invalid RAM contents")?;
            replace(
                cell,
                &format!("{}{i:X}", self.init_prefix),
                format!("{word:0256b}"),
            )?;
        }
        Ok(())
    }
}

pub(super) fn restore(
    layout: &Layout,
    original: &str,
    unpacked: &str,
    design: &mut Value,
) -> Result<Value, String> {
    let Tables {
        devices,
        logic,
        ram,
    } = &layout.0;
    let top = design
        .pointer_mut("/modules/top")
        .ok_or("missing routed top")?;
    let part = top["settings"]["arch.type"]
        .as_str()
        .and_then(|k| devices.get(k))
        .ok_or("missing device layout")?;
    let decoded = tiles(unpacked, part)?;
    check_tiles(&tiles(original, part)?, &decoded)?;
    let [row, col] = ram.power_bit;
    let mut powered: BTreeSet<_> = decoded
        .iter()
        .filter(|(k, v)| k.0 == ".ramb_tile" && (v[row].as_bytes()[col] == b'1') == part.ram_on)
        .map(|(k, _)| (k.1, k.2))
        .collect();
    let blocks = powered.len();
    let routing = routes(&top["netnames"], &logic.mux_suffix)?;
    let cells = top
        .get_mut("cells")
        .and_then(Value::as_object_mut)
        .ok_or("missing routed cells")?;
    let mut slots = BTreeSet::new();
    for cell in cells.values_mut() {
        let bel = cell["attributes"]["NEXTPNR_BEL"]
            .as_str()
            .ok_or("missing BEL")?
            .to_owned();
        let mut fields = bel.split('/');
        let x = fields
            .next()
            .and_then(|s| s.strip_prefix('X')?.parse().ok())
            .ok_or("bad BEL X")?;
        let y = fields
            .next()
            .and_then(|s| s.strip_prefix('Y')?.parse().ok())
            .ok_or("bad BEL Y")?;
        let name = fields.next().ok_or("bad BEL")?;
        if name == ram.bel || cell["type"] == ram.cell {
            if cell["type"] != ram.cell || name != ram.bel || !powered.remove(&(x, y)) {
                return Err(format!("inactive or duplicate RAM at {bel}"));
            }
            ram.restore(cell, &decoded, x, y, part)
                .map_err(|e| format!("{bel}: {e}"))?;
        } else if name.starts_with(&logic.bel_prefix) || cell["type"] == logic.cell {
            if cell["type"] != logic.cell {
                return Err(format!("unexpected cell at {bel}"));
            }
            let slot = name
                .strip_prefix(&logic.bel_prefix)
                .and_then(|s| s.parse().ok())
                .filter(|n: &usize| *n < 8)
                .ok_or("bad logic slot")?;
            if !slots.insert((x, y, slot)) {
                return Err(format!("duplicate logic BEL {bel}"));
            }
            let rows = decoded
                .get(&(".logic_tile", x, y))
                .ok_or("missing logic tile")?;
            logic
                .restore(cell, rows, (x, y, slot), &routing)
                .map_err(|e| format!("{bel}: {e}"))?;
        }
    }
    if !powered.is_empty() {
        return Err(format!("unaccounted active RAM {powered:?}"));
    }
    Ok(
        json!({"routing":"nextpnr", "ram_blocks":blocks, "ram_init_bits":blocks*4096,
        "logic_cells":slots.len(), "lut_bits":slots.len()*16}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    const LAYOUT: &str = include_str!("../../../../experiments/stage135/tiles.toml");

    #[test]
    fn pin_permutation_is_taken_from_the_route() {
        let logic = toml::from_str::<Layout>(LAYOUT).unwrap().0.logic;
        // Logical I0 on physical I1: physical address 2 in slot one is
        // row 3, bit 41. The reachable logical addresses are 0 and 1.
        // Also set unreachable physical address 3, row 2 bit 41.
        let mut row = "0".repeat(54);
        row.replace_range(41..42, "1");
        let zero = "0".repeat(54);
        let rows = [zero.as_str(), &zero, &row, &row];
        let nets = json!({"in":{"bits":[7],"attributes":{
            "ROUTING":"X3/Y5/lutff_1:in_0_lut;X3/Y5/3.5.lutff_1:in_1.->.3.5.lutff_1:in_0_lut;1"
        }}});
        let mut cell = json!({"connections":{"I0":[7],"I1":[],"I2":[],"I3":[]},
            "parameters":{"LUT_INIT":"0000000000000010","DFF_ENABLE":"0",
                "CARRY_ENABLE":"0","SET_NORESET":"0","ASYNC_SR":"0"}});
        let mut pips = routes(&nets, &logic.mux_suffix).unwrap();
        logic.restore(&mut cell, &rows, (3, 5, 1), &pips).unwrap();
        assert_eq!(cell["parameters"]["LUT_INIT"], "0000000000001010");
        *pips.values_mut().next().unwrap() =
            "X3/Y5/3.5.lutff_1:in_0.->.3.5.lutff_1:in_0_lut".into();
        let err = logic
            .restore(&mut cell, &rows, (3, 5, 1), &pips)
            .unwrap_err();
        assert!(err.contains("address 1"), "{err}");
    }

    #[test]
    fn only_blank_ram_contents_may_be_added() {
        let original = Tiles::from([((".ramb_tile", 3, 1), vec!["001"])]);
        let mut unpacked = original.clone();
        unpacked.insert((".ram_data", 3, 1), vec!["000"]);
        check_tiles(&original, &unpacked).unwrap();
        unpacked.insert((".ram_data", 3, 1), vec!["010"]);
        assert!(check_tiles(&original, &unpacked).is_err());
        unpacked.insert((".ramb_tile", 3, 1), vec!["011"]);
        assert!(check_tiles(&original, &unpacked)
            .unwrap_err()
            .contains("changed tile"));
    }
}
