// GateMate CCGM1A1 configuration replay. The netlist supplies routing,
// not the configuration used by the second simulation.
#include "cpe.hpp"
#include "ram.hpp"
#include <fstream>
#include <iomanip>
#include <iostream>
#include <regex>
#include <set>
#include <sstream>

using nlohmann::json;
using std::string;
using Fields = std::map<string, string>;

static void require(bool ok, const string &message)
{
    if (!ok)
        throw std::runtime_error(message);
}

static std::ifstream input(const char *path)
{
    std::ifstream file(path);
    require(file.good(), string("cannot open ") + path);
    return file;
}

static Fields config(const char *path)
{
    auto file = input(path);
    Fields result;
    std::set<string> sections;
    string line, section;
    unsigned row = 0;
    require(std::getline(file, line) && line == ".device CCGM1A1", "expected a CCGM1A1 configuration");
    // Each A1 has one die. A .bram_init section is 128 rows of 40 bytes,
    // little-endian within each row, unlike the netlist's binary strings.
    const std::regex header(R"((\.tile|\.bram|\.bram_init) 0 [0-9]+ [0-9]+|\.config 0)");
    while (std::getline(file, line)) {
        line.erase(line.find_last_not_of(" \r\t") + 1);
        if (line.empty())
            continue;
        if (line.front() == '.') {
            require(row == 0 || row == 128, "incomplete RAM initialization");
            require(std::regex_match(line, header) && sections.insert(line).second, "unexpected section " + line);
            section = line;
            row = 0;
            continue;
        }
        std::istringstream in(line);
        string key, bits, extra;
        require(!section.empty(), "configuration field outside a section");
        if (section.find(".bram_init ") == 0) {
            require(row < 128, "oversized RAM initialization");
            std::ostringstream name;
            name << ".bram " << section.substr(11) << " INIT_" << std::uppercase << std::hex
                 << std::setw(2) << std::setfill('0') << row++;
            key = name.str();
            for (unsigned i = 0; i < 40; ++i) {
                string byte;
                require((in >> byte) && byte.size() == 2 &&
                        byte.find_first_not_of("0123456789abcdefABCDEF") == string::npos,
                        "invalid byte at " + key);
                bits = std::bitset<8>(std::stoul(byte, nullptr, 16)).to_string() + bits;
            }
        } else {
            string field;
            require((in >> field >> bits) && bits.find_first_not_of("01") == string::npos,
                    "invalid field at " + section);
            key = section + " " + field;
        }
        require(!(in >> extra) && result.emplace(key, bits).second, "unexpected data at " + key);
    }
    require((row == 0 || row == 128) && !result.empty() && !file.bad(), "incomplete configuration");
    return result;
}

// gmunpack omits all-zero fields. Compare every non-zero field in both
// directions, including unused tiles, switch matrices and clock selectors.
static void compare(const Fields &one, const Fields &other)
{
    for (auto &[key, bits] : one) {
        if (bits.find('1') == string::npos)
            continue;
        require(other.count(key) && bits == other.at(key), "configuration differs at " + key);
    }
}

static string bel(const json &cell)
{
    return cell.at("attributes").at("NEXTPNR_BEL").get<string>();
}

// The FBGA324 bank names are rotated relative to the die. Check the
// packed GPIO BEL reached by each top-level port bit, not its cell name.
static json pins(const json &module, const char *path)
{
    const std::map<string, std::pair<int, int>> banks = {
        {"SA", {0, 27}}, {"SB", {0, 71}}, {"NA", {165, 27}}, {"NB", {165, 71}},
        {"EA", {59, 133}}, {"EB", {103, 133}}, {"WA", {7, 0}}, {"WB", {59, 0}}, {"WC", {103, 0}}
    };
    auto file = input(path);
    std::map<string, string> wanted;
    std::set<string> locations;
    const std::regex pin(R"ccf(Pin_(in|out)\s+"([^"]+)"\s+Loc\s*=\s*"IO_([NSEW][ABC])_([AB])([0-8])"\s*;\s*)ccf");
    string line;
    while (std::getline(file, line)) {
        if (line.empty())
            continue;
        std::smatch m;
        require(std::regex_match(line, m, pin), "unsupported CCF line: " + line);
        auto [x, y] = banks.at(m[3].str());
        int offset = 4 * std::stoi(m[5]) + (m[4] == "A" ? 0 : 2);
        if (x == 0 || x == 165)
            y += offset;
        else
            x += offset;
        string loc = "X" + std::to_string(x) + "Y" + std::to_string(y);
        require(locations.insert(loc).second && wanted.emplace(m[1].str() + ":" + m[2].str(), loc).second,
                "duplicate pin in CCF: " + line);
    }

    std::map<int, string> pads;
    std::set<string> selectors;
    for (auto &cell : module.at("cells")) {
        const auto &type = cell.at("type");
        if (type == "IOSEL")
            selectors.insert(bel(cell));
        if (type == "CPE_IBUF" || type == "CPE_OBUF") {
            const auto &pad = cell.at("connections").at(type == "CPE_IBUF" ? "I" : "O");
            require(pad.size() == 1 && pads.emplace(pad.at(0).get<int>(), bel(cell)).second,
                    "invalid GPIO " + bel(cell));
        }
    }
    json used = json::object();
    for (auto &port : module.at("ports").items()) {
        auto &bits = port.value().at("bits");
        const string dir = port.value().at("direction") == "input" ? "in:" : "out:";
        for (size_t i = 0; i < bits.size(); ++i) {
            string name = port.key();
            if (bits.size() > 1)
                name += "[" + std::to_string(i) + "]";
            const auto key = dir + name;
            require(wanted.count(key), "missing CCF entry for " + key);
            const string &loc = wanted.at(key);
            auto actual = pads.at(bits.at(i).get<int>());
            require(actual == loc + "/GPIO" && selectors.count(loc + "/IOSEL"), "pin mismatch at " + name +
                    ": " + actual + " vs " + loc);
            used[name] = actual;
        }
    }
    require(!used.empty() && used.size() == wanted.size() && used.size() == pads.size() &&
            pads.size() == selectors.size(), "unaccounted CCF, GPIO or IOSEL");
    return used;
}

static void restore_bram(json &cell, const Fields &decoded)
{
    const auto location = bel(cell);
    std::smatch m;
    require(std::regex_match(location, m, std::regex("X([0-9]+)Y([0-9]+)/RAM")), "invalid RAM BEL " + location);
    const int x = std::stoi(m[1]) - 35, y = std::stoi(m[2]) - 3;
    require(x >= 0 && x < 128 && !(x % 32) && y >= 0 && y < 128 && !(y % 16), "invalid RAM site " + location);
    string prefix = ".bram 0 " + std::to_string(x / 32) + " " + std::to_string(y / 16) + " ";
    auto &params = cell.at("parameters");
    json image = json::object();
    for (auto &[key, bits] : decoded) {
        if (key.find(prefix) != 0)
            continue;
        auto name = key.substr(prefix.size());
        require(params.contains(name) && params.at(name) == bits, "RAM mismatch at " + key);
        image[name] = bits;
    }
    for (auto &item : params.items()) {
        auto &name = item.key();
        if (!image.contains(name) && name.find("RAM_cfg_") == 0)
            require(item.value().get<string>().find('1') == string::npos, "missing RAM field " + name);
    }
    params = std::move(image);
    restore_ram(cell);
}

static void write_view(const char *path, const string &name, json module)
{
    std::ofstream out(path);
    out.exceptions(std::ios::badbit | std::ios::failbit);
    json net;
    net["modules"][name] = std::move(module);
    out << net << '\n';
    out.close();
}

int main(int argc, char **argv) try
{
    require(argc == 9, "usage: gmrestore map.json mapped.json routed.json route.txt unpacked.txt pins.ccf routed-view.json restored.json");
    const auto map = json::parse(input(argv[1]));
    const auto top = map.at("top").get<string>();
    size_t memories = 0;
    for (auto &symbol : map.at("paths")) {
        const auto &def = map.at("definitions").at(symbol.get<string>());
        if (def.contains("memories"))
            memories += def.at("memories").size();
    }
    const auto synthesis = json::parse(input(argv[2]));
    size_t brams = 0;
    for (auto &cell : synthesis.at("modules").at(top).at("cells"))
        if (cell.at("type") == "CC_BRAM_20K")
            ++brams;
    require(memories <= 1 && memories == brams, "expected one CC_BRAM_20K per declared memory, at most one");

    auto net = json::parse(input(argv[3]));
    auto &route = net.at("modules").at("top");
    const auto expected = config(argv[4]);
    const auto image = config(argv[5]);
    compare(expected, image);
    compare(image, expected);
    auto pads = pins(route, argv[6]);
    // The packer retains empty sockets (including the unnamed FF EN
    // placeholder and the RAMIO half not used by RAMO). The reference
    // simulation cells intentionally omit those inactive ports.
    for (auto &cell : route.at("cells")) {
        auto &ports = cell.at("connections");
        for (auto it = ports.begin(); it != ports.end();) {
            if (it.value().empty()) {
                cell.at("port_directions").erase(it.key());
                it = ports.erase(it);
            } else {
                ++it;
            }
        }
    }
    auto restored = route;
    size_t luts = 0, flops = 0, rams = 0;
    for (auto &entry : route.at("cells").items()) {
        auto &cell = entry.value();
        auto &decoded = restored.at("cells").at(entry.key());
        const string type = cell.at("type");
        if (type == "RAM") {
            restore_bram(decoded, image);
            restore_ram(cell);
            ++rams;
        } else if (type == "CPE_FF" || type == "CPE_L2T4") {
            restore_cpe(decoded, expected, image);
            if (type == "CPE_FF")
                ++flops;
            else
                ++luts;
        }
    }
    require(luts && flops && rams == memories, "missing routed LUT, FF or RAM");
    write_view(argv[7], top, std::move(route));
    write_view(argv[8], top, std::move(restored));
    std::cout << json{{"top", top}, {"package", "FBGA324"}, {"pins", pads}, {"lut_trees", luts},
                      {"flip_flops", flops}, {"ram_init_bits", rams * 20480}, {"decoded_fields", image.size()},
                      {"readback", "configuration"}} << '\n';
    return 0;
} catch (const std::exception &error) {
    std::cerr << "gmrestore: " << error.what() << '\n';
    return 1;
}
