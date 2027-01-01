#pragma once

#include <bitset>
#include <stdexcept>
#include <string>
#include <utility>
#include <nlohmann/json.hpp>

// Invert the split-RAM packing in nextpnr 4f840b1d, pack_bram.cc. Only
// restore the primitive boundary. The clock, pin nets and external CPEs are
// those of the routed design; Yosys cells_sim.v provides the memory behavior.
inline void restore_ram(nlohmann::json &cell)
{
    using json = nlohmann::json;
    const auto &params = cell.at("parameters");
    const auto &pins = cell.at("connections");
    auto cfg = [&](const std::string &field) {
        const std::string key = "RAM_cfg_" + field;
        // gmunpack omits fields whose complete encoding is zero.
        if (!params.contains(key))
            return 0U;
        const auto &bits = params.at(key).get_ref<const std::string &>();
        if (bits.empty() || bits.size() > 8 || bits.find_first_not_of("01") != std::string::npos)
            throw std::runtime_error("invalid GateMate memory field: " + key);
        return static_cast<unsigned>(std::stoul(bits, nullptr, 2));
    };
    if (cell.at("type") != "RAM" || cfg("sram_mode") != 1 || cfg("ecc_enable") ||
        cfg("cascade_enable") || cfg("fifo_sync_enable") || cfg("fifo_async_enable") ||
        cfg("forward_a_addr") || cfg("forward_b_addr") || cfg("datbm_sel"))
        throw std::runtime_error("expected a non-ECC GateMate 20K TDP RAM");

    auto active = [&](const std::string &half) {
        return cfg("input_config_a" + half) || cfg("output_config_a" + half) ||
               cfg("input_config_b" + half) || cfg("output_config_b" + half);
    };
    const bool second = active("1");
    if (active("0") == second)
        throw std::runtime_error("expected exactly one active GateMate RAM half");
    const std::string half = second ? "1" : "0";
    json model = {{"RAM_MODE", "TDP"}, {"ECC_EN", "0"}};
    json ports = json::object();
    json directions = json::object();

    auto init_key = [](unsigned row) {
        constexpr char hex[] = "0123456789ABCDEF";
        return std::string("INIT_") + hex[row >> 4] + hex[row & 15];
    };
    // JSON parameters are MSB first. Two consecutive 320-bit configuration
    // rows interleave pairs of 40-bit words, half 1 above half 0 in each pair.
    for (unsigned row = 0; row < 64; ++row) {
        std::string word;
        word.reserve(320);
        for (unsigned i : {2 * row + 1, 2 * row}) {
            const auto &bits = params.at(init_key(i)).get_ref<const std::string &>();
            if (bits.size() != 320 || bits.find_first_not_of("01") != std::string::npos)
                throw std::runtime_error("invalid GateMate memory data: " + init_key(i));
            for (unsigned pair = 0; pair < 320; pair += 80)
                word.append(bits, pair + (second ? 0 : 40), 40);
        }
        model[init_key(row)] = std::move(word);
    }

    // jsonwrite.cc groups bus bits starting at the first port index. The
    // lone active half's WEA[39:20], for example, still starts at index 0
    // of the JSON array. Only the address bus keeps the half in its name.
    auto wire = [&](const std::string &name, unsigned min_width, unsigned max_width) -> json {
        if (!pins.contains(name))
            throw std::runtime_error("missing GateMate RAM port: " + name);
        const auto &signals = pins.at(name);
        if (!signals.is_array() || signals.size() < min_width || signals.size() > max_width)
            throw std::runtime_error("invalid GateMate RAM port width: " + name);
        for (const auto &bit : signals)
            if (!bit.is_number_integer() || bit < 0)
                throw std::runtime_error("invalid GateMate RAM wire: " + name);
        return signals;
    };

    for (const std::string &side : {std::string("A"), std::string("B")}) {
        const std::string group = (side == "A" ? "a" : "b") + half;
        const std::string prefix = side + "_";
        auto width = [&](const std::string &key) {
            const unsigned code = cfg(key + group);
            constexpr unsigned widths[] = {0, 1, 2, 5, 10, 20};
            if (code > 5)
                throw std::runtime_error("unsupported GateMate RAM port width");
            return widths[code];
        };
        const unsigned rd = width("output_config_");
        const unsigned wr = width("input_config_");
        model[prefix + "RD_WIDTH"] = std::bitset<32>(rd).to_string();
        model[prefix + "WR_WIDTH"] = std::bitset<32>(wr).to_string();
        if (!rd && !wr)
            continue;

        const unsigned polarity = cfg("inversion_" + group);
        model[prefix + "CLK_INV"] = (polarity & 4) ? "1" : "0";
        model[prefix + "WE_INV"] = (polarity & 2) ? "1" : "0";
        model[prefix + "EN_INV"] = (polarity & 1) ? "1" : "0";
        model[prefix + "WR_MODE"] = cfg(group + "_writemode") ? "WRITE_THROUGH" : "NO_CHANGE";
        model[prefix + "DO_REG"] = cfg(group + "_set_outputreg") ? "1" : "0";

        const std::string forward = "forward_" + group + "_";
        std::string clock;
        switch (cfg(forward + "clk")) {
        case 0: clock = "CLK" + side; break;
        case 0x23: clock = "CLOCK1"; break;
        case 0x33: clock = "CLOCK2"; break;
        case 0x03: clock = "CLOCK3"; break;
        case 0x13: clock = "CLOCK4"; break;
        default: throw std::runtime_error("unsupported GateMate RAM clock source");
        }
        auto control = [&](const std::string &key, const std::string &net) -> json {
            switch (cfg(forward + key)) {
            case 0: return wire(net + side, 1, 1);
            case 0x03: return json::array({"0"});
            case 0x13: return json::array({"1"});
            default: throw std::runtime_error("unsupported GateMate RAM control: " + key);
            }
        };
        ports[prefix + "CLK"] = wire(clock, 1, 1);
        ports[prefix + "EN"] = control("en", "EN");
        ports[prefix + "WE"] = control("we", "GLWE");
        ports[prefix + "ADDR"] = wire("ADDR" + side + half, 16, 16);
        if (wr) {
            ports[prefix + "DI"] = wire("DI" + side, wr, 20);
            ports[prefix + "BM"] = wire("WE" + side, wr, 20);
        }
        if (rd)
            ports[prefix + "DO"] = wire("DO" + side, rd, 20);
    }
    for (const auto &pin : ports.items())
        directions[pin.key()] = pin.key() == "A_DO" || pin.key() == "B_DO" ? "output" : "input";

    cell["type"] = "CC_BRAM_20K";
    cell["parameters"] = std::move(model);
    cell["connections"] = std::move(ports);
    cell["port_directions"] = std::move(directions);
}
