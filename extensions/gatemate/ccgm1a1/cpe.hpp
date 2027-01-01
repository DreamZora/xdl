#pragma once

#include <bitset>
#include <charconv>
#include <cstddef>
#include <map>
#include <stdexcept>
#include <string>
#include <system_error>
#include <nlohmann/json.hpp>

// Reuse the routed connectivity and pin permutation. Only the locked route
// and its expected configuration may establish polarity; the image under test
// must never calibrate itself. See the A1 mapping references in stage-181.md.
inline void restore_cpe(nlohmann::json &cell, const std::map<std::string, std::string> &expected,
                        const std::map<std::string, std::string> &decoded)
{
    const auto type = cell.at("type").get<std::string>();
    if (type != "CPE_L2T4" && type != "CPE_FF")
        return;

    const auto bel = cell.at("attributes").at("NEXTPNR_BEL").get<std::string>();
    const auto invalid = [&](const std::string &field) {
        return std::runtime_error("incompatible CCGM1A1 configuration at " + bel + ": " + field);
    };
    const char *cursor = bel.data(), *end = cursor + bel.size();
    const auto coordinate = [&](char axis, unsigned limit) {
        if (cursor == end || *cursor++ != axis)
            throw invalid("BEL coordinate");
        unsigned pos;
        auto result = std::from_chars(cursor, end, pos);
        if (result.ec != std::errc{} || pos < 3 || pos > limit)
            throw invalid("BEL outside core");
        cursor = result.ptr;
        return pos - 1;
    };
    // nextpnr includes two border columns/rows. A configuration tile is a
    // 2x2 group numbered 1..4 in column order, on die zero of the A1.
    const auto col = coordinate('X', 162);
    const auto row = coordinate('Y', 130);
    const std::string suffix(cursor, end);
    const std::string family = type == "CPE_FF" ? "/CPE_FF_" : "/CPE_LT_";
    const bool upper = suffix == family + "U";
    if (!upper && suffix != family + "L")
        throw invalid("BEL type");
    const auto prefix = ".tile 0 " + std::to_string(col / 2) + " " + std::to_string(row / 2) +
                        " CPE" + std::to_string(1 + 2 * (col % 2) + row % 2) + ".";

    auto &params = cell.at("parameters");
    const auto field = [&](const std::string &name, std::size_t width, const std::string &logical,
                           unsigned invertible = 0) {
        const auto key = prefix + name;
        const auto read = [&](const std::string &bits) {
            if (bits.size() != width || bits.find_first_not_of("01") != std::string::npos)
                throw invalid(key);
            return static_cast<unsigned>(std::stoul(bits, nullptr, 2));
        };
        // Peppercorn omits all-zero fields when reading the bitstream.
        const auto value = [&](const auto &words) {
            auto it = words.find(key);
            return it == words.end() ? 0u : read(it->second);
        };
        const unsigned reference = value(expected);
        const unsigned image = value(decoded);
        const unsigned original = params.contains(logical) ? read(params.at(logical).get<std::string>()) : 0u;
        const auto normalize = [width](unsigned raw, unsigned mask) {
            if (!mask)
                return raw;
            if (width == 2)
                return 3u - raw;
            // A LUT2 input inversion permutes truth table addresses.
            unsigned result = 0;
            for (unsigned index = 0; index < width; ++index)
                result |= ((raw >> (index ^ mask)) & 1u) << index;
            return result;
        };
        unsigned mask = 0;
        // Both FFs use one INIT field. A half with no logical INIT may
        // acquire a physical power-on state from the other half.
        if (name == "FF_INIT" && (reference == 1 || image == 1))
            throw invalid(key);
        if (name != "FF_INIT" || params.contains(logical)) {
            // Disconnected pins cannot carry an inverting route.
            while ((mask & ~invertible) || normalize(reference, mask) != original) {
                if (mask == invertible)
                    throw invalid(key);
                ++mask;
            }
        }
        params[logical] = std::bitset<4>(normalize(image, mask)).to_string().substr(4 - width);
    };

    const auto &ports = cell.at("connections");
    const auto wired = [&](const char *pin) { return ports.contains(pin) && !ports.at(pin).empty(); };
    if (type == "CPE_L2T4") {
        // repack_cpe always emits this 1-bit tag to the routed JSON.
        if (!params.contains("L2T4_UPPER") || params.at("L2T4_UPPER") != (upper ? "1" : "0"))
            throw invalid("L2T4_UPPER");
        const auto pin_mask = [&](const char *first, const char *second) {
            return (wired(first) ? 1u : 0u) | (wired(second) ? 2u : 0u);
        };
        const bool alt2 = params.value(upper ? "C_I1" : "C_I3", std::string("0")) == "1";
        const bool alt4 = params.value(upper ? "C_I2" : "C_I4", std::string("0")) == "1";
        field(upper ? "INIT_L00" : "INIT_L02", 4, "INIT_L00", pin_mask("IN1", alt2 ? "PINY1" : "IN2"));
        field(upper ? "INIT_L01" : "INIT_L03", 4, "INIT_L01",
              pin_mask("IN3", alt4 ? (upper ? "CINX" : "PINX") : "IN4"));
        field(upper ? "INIT_L10" : "INIT_L11", 4, "INIT_L10");
        if (upper) {
            field("C_I1", 1, "C_I1");
            field("C_I2", 1, "C_I2");
        } else {
            field("C_I3", 1, "C_I3");
            field("C_I4", 1, "C_I4");
            field("C_HORIZ", 1, "C_HORIZ");
            field("C_FUNCTION", 3, "C_FUNCTION");
            field("INIT_L20", 4, "INIT_L20");
        }
        return;
    }

    const bool set = params.value("C_EN_SR", std::string("0")) == "1";
    field("C_CPE_CLK", 2, "C_CPE_CLK", wired("CLK"));
    field("C_CPE_EN", 2, "C_CPE_EN", wired("EN"));
    field("C_CPE_RES", 2, "C_CPE_RES", !set && wired("SR"));
    field("C_CPE_SET", 2, "C_CPE_SET", set && wired("SR"));
    field("C_EN_SR", 1, "C_EN_SR");
    field("C_CLKSEL", 1, "C_CLKSEL");
    field("C_ENSEL", 1, "C_ENSEL");
    field("FF_INIT", 2, "FF_INIT");
}
