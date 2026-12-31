import("core.base.json")
import("lib.detect.find_program")

function _fails(argv, opt)
    local failopt = table.join(opt, {try = true, stdout = os.nuldev(), stderr = os.nuldev()})
    return os.execv(os.programfile(), argv, failopt) ~= 0
end

function _test_outputs(dir, opt, xdl)
    os.cp(path.join(os.scriptdir(), "src", "lane.xdl"), dir)
    os.cp(path.join(os.scriptdir(), "src", "top.xdl"), path.join(dir, "top module.xdl"))
    local project = path.join(dir, "xmake.lua")
    io.writefile(project, [[
set_targetdir("out dir")
target("implicit")
    add_rules("@addon/xdl/build")
    add_files("lane.xdl")
for _, mode in ipairs({"sv", "verilog", "rtlil", "gates", "ir", "timing", "signature", "verification",
                       "sources", "source-graph", "map", "netmap"}) do
    target(mode)
        add_rules("@addon/xdl/build", {format = mode})
        add_files("lane.xdl")
        add_files("top module.xdl", {top = true})
        add_values("xdl.params", "N=5")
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
        assert(data.format:startswith("xdl-" .. (formats[mode] or mode) .. "-"))
    end
    local info = os.iorunv(os.programfile(), {"show", "-t", "verilog", "--format=json"}, opt)
    local details = json.decode(info)
    assert(details.kind == "binary")
    assert(details.linker.program == xdl)
    assert(not os.iorunv(os.programfile(), {"-v"}, opt):find("--emit", 1, true))
    os.rm(path.join(dir, "out dir", "verilog.v"))
    os.runv(os.programfile(), {"build", "verilog"}, opt)
    assert(read("verilog.v"):find("module top", 1, true))
    os.runv(os.programfile(), {"clean"}, opt)
    assert(not os.isfile(path.join(dir, "out dir", "sv.sv")))
    io.writefile(project, [[
target("ambiguous")
    add_rules("@addon/xdl/build")
    add_files("*.xdl")
]])
    os.runv(os.programfile(), {"f", "-c", "-y"}, opt)
    assert(_fails({}, opt))
end

function _test_roots(dir, opt)
    os.mkdir(path.join(dir, "a", "local"))
    os.mkdir(path.join(dir, "b", "local"))
    io.writefile(path.join(dir, "xmake.lua"), [[
target("imported")
    add_rules("@addon/xdl/build")
    add_includedirs("a", "b")
    add_files("top.xdl")
    set_targetdir("out")
]])
    io.writefile(path.join(dir, "top.xdl"), [[
import local.arith
module top(in a: uint[8], out y: uint[8]) {
    inst u = arith.lane(a = a)
    drive y = u.y
}
]])
    local index = path.join(dir, "a", "local", "arith.xdl")
    local duplicate = path.join(dir, "b", "local", "arith.xdl")
    io.writefile(index, 'library arith { export lane from "lane.xdl" }')
    local lane = path.join(dir, "a", "local", "lane.xdl")
    os.cp(path.join(os.scriptdir(), "src", "lane.xdl"), lane)
    -- Only the edited leaf may invalidate the output, even on fast builders.
    local earlier = {mtime = os.time() - 10}
    os.touch(index, earlier)
    os.touch(path.join(dir, "top.xdl"), earlier)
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

function _test_project(dir, opt, xdl)
    local board = path.join(dir, "my board")
    os.mkdir(board)
    io.writefile(path.join(dir, "xmake.lua"), [[
target("echo")
    add_rules("@addon/xdl/project", {format = "verilog"})
    add_files("my board/xdl.toml")
    set_values("xdl.config", "wide")
    set_values("xdl.locked", true)
    set_targetdir("out")
]])
    local manifest = path.join(board, "xdl.toml")
    io.writefile(manifest, [=[
version = 1
top = "echo"
source = "echo.xdl"
tests = { smoke = "test.jsonl" }

[[config]]
name = "wide"
params = { N = 16 }
]=])
    io.writefile(path.join(board, "echo.xdl"), [[
module echo[N: pos = 8](in a: uint[N], out y: uint[N]) {
    drive y = a
}
]])
    local vectors = path.join(board, "test.jsonl")
    io.writefile(vectors, '{"inputs":{"a":3},"expect":{"y":3}}\n')
    os.runv(xdl, {"project", manifest, "--write-lock"}, opt)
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
    os.rm(path.join(board, "xdl.lock"))
    assert(_fails({}, opt))
end

function _test_create(dir, opt)
    os.runv(os.programfile(), {"create", "-l", "xdl", "led-blink"}, opt)
    opt.curdir = path.join(dir, "led-blink")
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
end

-- Install only into a temporary registry. Accept an unpacked release directory
-- so verification never falls back to the working tree for missing files.
function main(addon)
    local xdl = assert(find_program(os.getenv("XDL") or "xdl"), "set XDL to the path of the compiler")
    local root = path.absolute(os.tmpfile() .. ".dir")
    os.mkdir(root)
    local registry = path.join(root, "global")
    local source = path.absolute(addon or path.join(os.scriptdir(), ".."))
    os.execv(os.programfile(), {"addon", "--install", source}, {
        curdir = root, setenvs = {XMAKE_GLOBALDIR = registry, XMAKE_CONFIGDIR = root}
    })
    local tests = {outputs = _test_outputs, roots = _test_roots, project = _test_project, create = _test_create}
    for _, case in ipairs({"outputs", "roots", "project", "create"}) do
        local dir = path.join(root, case)
        os.mkdir(dir)
        local opt = {curdir = dir, setenvs = {XMAKE_GLOBALDIR = registry, XMAKE_CONFIGDIR = dir, XDL = xdl}}
        print("XDL: %s", case)
        tests[case](dir, opt, xdl)
    end
    os.rm(root)
end
