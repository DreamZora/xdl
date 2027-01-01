import("core.base.json")
import("lib.detect.find_program")

function _fails(argv, opt)
    local failopt = table.join(opt, {try = true, stdout = os.nuldev(), stderr = os.nuldev()})
    return os.execv(os.programfile(), argv, failopt) ~= 0
end

function _test_outputs(dir, opt, xumi)
    os.cp(path.join(os.scriptdir(), "src", "lane.xum"), dir)
    os.cp(path.join(os.scriptdir(), "src", "top.xum"), path.join(dir, "top module.xum"))
    local project = path.join(dir, "xmake.lua")
    io.writefile(project, [[
set_targetdir("out dir")
target("implicit")
    add_rules("@addon/xumi/build")
    add_files("lane.xum")
for _, mode in ipairs({"sv", "verilog", "rtlil", "gates", "ir", "timing", "signature", "verification",
                       "sources", "source-graph", "map", "netmap"}) do
    target(mode)
        add_rules("@addon/xumi/build", {format = mode})
        add_files("lane.xum")
        add_files("top module.xum", {top = true})
        add_values("xumi.params", "N=5")
end
]])
    local function read(name)
        return io.readfile(path.join(dir, "out dir", name))
    end
    os.runv(os.programfile(), {"build", "-y"}, opt)
    assert(read("implicit.sv"):find("module lane", 1, true))
    for _, name in ipairs({"sv.sv", "verilog.v"}) do
        assert(read(name):find("module top", 1, true))
        assert(read(name):find("[4:0] a", 1, true))
    end
    local words = read("rtlil.il")
    local gates = read("gates.gates.il")
    assert(words:find("wire width 5 input 1", 1, true))
    assert(words:find("cell $add ", 1, true))
    assert(gates:find("wire width 5 input 1", 1, true))
    assert(gates:find("cell $_XOR_ ", 1, true))
    assert(not gates:find("cell $add ", 1, true))
    local formats = {ir = "project", map = "rtl-map"}
    for _, mode in ipairs({"ir", "timing", "signature", "verification", "sources", "source-graph", "map", "netmap"}) do
        local data = json.decode(read(mode .. "." .. mode .. ".json"))
        assert(data.format:startswith("xumi-" .. (formats[mode] or mode) .. "-"))
    end
    local info = os.iorunv(os.programfile(), {"show", "-t", "verilog", "--format=json"}, opt)
    local details = json.decode(info)
    assert(details.kind == "binary")
    assert(details.linker.program == xumi)
    assert(not os.iorunv(os.programfile(), {"-v"}, opt):find("--emit", 1, true))
    os.rm(path.join(dir, "out dir", "verilog.v"))
    os.runv(os.programfile(), {"build", "verilog"}, opt)
    assert(read("verilog.v"):find("module top", 1, true))
    os.runv(os.programfile(), {"clean"}, opt)
    assert(not os.isfile(path.join(dir, "out dir", "sv.sv")))
    io.writefile(project, [[
target("ambiguous")
    add_rules("@addon/xumi/build")
    add_files("*.xum")
]])
    os.runv(os.programfile(), {"f", "-c", "-y"}, opt)
    assert(_fails({}, opt))
end

function _test_roots(dir, opt)
    os.mkdir(path.join(dir, "a", "local"))
    os.mkdir(path.join(dir, "b", "local"))
    io.writefile(path.join(dir, "xmake.lua"), [[
target("imported")
    add_rules("@addon/xumi/build")
    add_includedirs("a", "b")
    add_files("top.xum")
    set_targetdir("out")
]])
    io.writefile(path.join(dir, "top.xum"), [[
import local.arith
module top(in a: uint[8], out y: uint[8]) {
    inst u = arith.lane(a = a)
    drive y = u.y
}
]])
    local index = path.join(dir, "a", "local", "arith.xum")
    local duplicate = path.join(dir, "b", "local", "arith.xum")
    io.writefile(index, 'library arith { export lane from "lane.xum" }')
    local lane = path.join(dir, "a", "local", "lane.xum")
    os.cp(path.join(os.scriptdir(), "src", "lane.xum"), lane)
    -- Only the edited leaf may invalidate the output, even on fast builders.
    local earlier = {mtime = os.time() - 10}
    os.touch(index, earlier)
    os.touch(path.join(dir, "top.xum"), earlier)
    os.runv(os.programfile(), {"build", "-y"}, opt)
    local artifact = path.join(dir, "out", "imported.sv")
    local before = io.readfile(artifact)
    io.gsub(lane, "a %+%% 1", "a -%% 1")
    -- Force a coarse timestamp collision without depending on host speed.
    local tick = math.floor(os.mtime(artifact))
    os.touch(artifact, {mtime = tick})
    os.touch(lane, {mtime = tick})
    os.runv(os.programfile(), {}, opt)
    assert(before ~= io.readfile(artifact))
    assert(not os.iorunv(os.programfile(), {"-v"}, opt):find("--emit", 1, true))
    os.cp(index, duplicate)
    assert(_fails({}, opt))
    os.rm(duplicate)
    os.runv(os.programfile(), {}, opt)
end

function _test_project(dir, opt, xumi)
    local board = path.join(dir, "my board")
    os.mkdir(board)
    io.writefile(path.join(dir, "xmake.lua"), [[
target("echo")
    add_rules("@addon/xumi/project", {format = "verilog"})
    add_files("my board/xumi.toml")
    set_values("xumi.config", "wide")
    set_values("xumi.locked", true)
    set_targetdir("out")
]])
    local manifest = path.join(board, "xumi.toml")
    io.writefile(manifest, [=[
version = 1
top = "echo"
source = "echo.xum"
tests = { smoke = "test.jsonl" }

[[config]]
name = "wide"
params = { N = 16 }
]=])
    io.writefile(path.join(board, "echo.xum"), [[
module echo[N: pos = 8](in a: uint[N], out y: uint[N]) {
    drive y = a
}
]])
    local vectors = path.join(board, "test.jsonl")
    io.writefile(vectors, '{"inputs":{"a":3},"expect":{"y":3}}\n')
    os.runv(xumi, {"project", manifest, "--write-lock"}, opt)
    os.runv(os.programfile(), {"build", "-y"}, opt)
    local output = path.join(dir, "out", "echo.v")
    local rtl = io.readfile(output)
    assert(rtl:find("[15:0] a", 1, true))
    assert(not os.iorunv(os.programfile(), {"-v"}, opt):find("--emit", 1, true))
    io.writefile(vectors, '{"inputs":{"a":3},"expect":{"y":2}}\n')
    assert(_fails({}, opt))
    assert(io.readfile(output) == rtl)
    io.writefile(vectors, '{"inputs":{"a":4},"expect":{"y":4}}\n')
    assert(os.iorunv(os.programfile(), {"-v"}, opt):find("--emit v", 1, true))
    local report = os.iorunv(os.programfile(), {"run", "echo"}, opt)
    assert(json.decode(report).status == "passed")
    os.rm(path.join(board, "xumi.lock"))
    assert(_fails({}, opt))
end

function _test_project_maps(dir, opt, xumi)
    io.writefile(path.join(dir, "xmake.lua"), [[
set_targetdir("my outputs")
for _, mode in ipairs({"sv", "verilog", "map", "netmap"}) do
    target(mode)
        add_rules("@addon/xumi/project", {format = mode, map = mode == "sv" or mode == "verilog"})
        add_files("xumi.toml")
        set_values("xumi.config", "wide")
end
]])
    local manifest = path.join(dir, "xumi.toml")
    local vectors = path.join(dir, "wide.jsonl")
    local source = path.join(dir, "echo.xum")
    io.writefile(manifest, [=[
version = 1
top = "echo"
source = "echo.xum"
tests = { smoke = "narrow.jsonl" }

[[config]]
name = "wide"
params = { N = 16 }
tests = { smoke = "wide.jsonl" }
]=])
    local text = "module echo[N: pos = 8](in a: uint[N], out y: uint[N]) { drive y = a }"
    io.writefile(source, text)
    io.writefile(path.join(dir, "narrow.jsonl"), '{"inputs":{"a":3},"expect":{"y":3}}\n')
    local expected = '{"inputs":{"a":1024},"expect":{"y":1024}}\n'
    io.writefile(vectors, expected)
    os.runv(os.programfile(), {"build", "-y"}, opt)
    local out = path.join(dir, "my outputs")
    local dual = json.loadfile(path.join(out, "map.map.json"))
    local net = json.loadfile(path.join(out, "netmap.netmap.json"))
    assert(dual.format == "xumi-rtl-map-v1" and net.format == "xumi-netmap-v1")
    assert(net.outputs.gates and net.outputs.rtlil)
    for mode, name in pairs({sv = "sv.sv", v = "verilog.v"}) do
        local rtl = path.join(out, name)
        local sidecar = rtl .. ".map.json"
        local map = json.loadfile(sidecar)
        assert(io.readfile(rtl):find("[15:0] a", 1, true))
        assert(map.format == "xumi-rtl-target-map-v1" and map.target == mode)
        assert(map.outputs[mode].sha256 == dual.outputs[mode].sha256)
        os.runv(xumi, {"project", manifest, "--config", "wide", "--verify-map", sidecar,
                       "--verify-" .. mode, rtl}, opt)
    end
    assert(not os.iorunv(os.programfile(), {"-v"}, opt):find("--emit", 1, true))
    local rtl = path.join(out, "sv.sv")
    local sidecar = rtl .. ".map.json"
    local before, locations = io.readfile(rtl), io.readfile(sidecar)
    os.rm(sidecar)
    os.runv(os.programfile(), {"build", "sv"}, opt)
    assert(io.readfile(rtl) == before and io.readfile(sidecar) == locations)
    io.writefile(sidecar, "{}\n")
    os.runv(os.programfile(), {"build", "sv"}, opt)
    assert(io.readfile(sidecar) == locations)
    io.writefile(source, "// moved\n" .. text)
    io.writefile(vectors, '{"inputs":{"a":1024},"expect":{"y":0}}\n')
    assert(_fails({"build", "sv"}, opt))
    assert(io.readfile(rtl) == before and io.readfile(sidecar) == locations)
    io.writefile(vectors, expected)
    os.runv(os.programfile(), {"build", "sv"}, opt)
    assert(io.readfile(rtl) ~= before and io.readfile(sidecar) ~= locations)
    os.runv(xumi, {"project", manifest, "--config", "wide", "--verify-map", sidecar, "--verify-sv", rtl}, opt)
    os.runv(os.programfile(), {"clean"}, opt)
    assert(not os.isfile(rtl) and not os.isfile(sidecar))
    assert(not os.isfile(path.join(out, "verilog.v.map.json")))
end

function _test_create(dir, opt)
    os.runv(os.programfile(), {"create", "-l", "xumi", "led-blink"}, opt)
    opt.curdir = path.join(dir, "led-blink")
    assert(os.isfile(path.join(opt.curdir, "src", "blink.xum")))
    os.runv(os.programfile(), {"build", "-y"}, opt)
    assert(#os.files(path.join(opt.curdir, "build", "**", "led-blink.sv")) == 1)
    local output = os.iorunv(os.programfile(), {"run", "led-blink"}, opt)
    assert(output:find('"checked":7', 1, true))
    -- Explicit arguments replace the template's short simulation clock.
    assert(_fails({"run", "led-blink", "--sim", "tests/blink.jsonl"}, opt))
    io.writefile(path.join(opt.curdir, "tests", "events.jsonl"), [[
{"inputs":{"clk":0,"rst":1}}
{"inputs":{"clk":1,"rst":1},"expect":{"led":0}}
]])
    local events = os.iorunv(os.programfile(), {"run", "-w", "tests", "led-blink", "--events", "events.jsonl"}, opt)
    assert(events:find('"events":2', 1, true))

    -- Check that the timing file reaches the compiler as a constraint, not a module.
    io.writefile(path.join(opt.curdir, "board.xumt"), "timing for blink { clock clk = 50MHz }")
    io.writefile(path.join(opt.curdir, "xmake.lua"), [[
target("board")
    add_rules("@addon/xumi/build", {format = "timing"})
    add_files("src/blink.xum", "board.xumt")
    set_targetdir("out")
]])
    os.runv(os.programfile(), {"f", "-c", "-y"}, opt)
    os.runv(os.programfile(), {}, opt)
    local timing = json.loadfile(path.join(opt.curdir, "out", "board.timing.json"))
    assert(timing.clocks[1].period_ns == "20")
end

-- Install only into a temporary registry. Accept an unpacked release directory
-- so verification never falls back to the working tree for missing files.
function main(addon)
    local xumi = assert(find_program(os.getenv("XUMI") or "xumi"), "set XUMI to the path of the compiler")
    local root = path.absolute(os.tmpfile() .. ".dir")
    os.mkdir(root)
    local registry = path.join(root, "global")
    local source = path.absolute(addon or path.join(os.scriptdir(), ".."))
    os.execv(os.programfile(), {"addon", "--install", source}, {
        curdir = root, setenvs = {XMAKE_GLOBALDIR = registry, XMAKE_CONFIGDIR = root}
    })
    local tests = {outputs = _test_outputs, roots = _test_roots, project = _test_project,
                   project_maps = _test_project_maps, create = _test_create}
    for _, case in ipairs({"outputs", "roots", "project", "project_maps", "create"}) do
        local dir = path.join(root, case)
        os.mkdir(dir)
        local opt = {curdir = dir, setenvs = {XMAKE_GLOBALDIR = registry, XMAKE_CONFIGDIR = dir, XUMI = xumi}}
        print("Xumi: %s", case)
        tests[case](dir, opt, xumi)
    end
    os.rm(root)
end
