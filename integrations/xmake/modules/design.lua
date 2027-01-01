--!A cross-platform build utility based on Lua
--
-- Licensed under the Apache License, Version 2.0 (the "License");
-- you may not use this file except in compliance with the License.
-- You may obtain a copy of the License at
--
--     http://www.apache.org/licenses/LICENSE-2.0
--
-- Unless required by applicable law or agreed to in writing, software
-- distributed under the License is distributed on an "AS IS" BASIS,
-- WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
-- See the License for the specific language governing permissions and
-- limitations under the License.
--
-- Copyright (C) 2015-present, Xmake Open Source Community.
--
-- @author      Zmmfly
-- @file        design.lua
-- Modified for Xumi: handle .xum sources and distinguish within-second edits on older Xmake.
--

import("core.base.json")
import("core.base.option")
import("core.project.depend")
import("utils.progress")

local extensions = {
    sv = ".sv", verilog = ".v", rtlil = ".il", gates = ".gates.il",
    ir = ".ir.json", signature = ".signature.json", timing = ".timing.json",
    verification = ".verification.json", map = ".map.json", netmap = ".netmap.json",
    sources = ".sources.json", ["source-graph"] = ".source-graph.json",
    ["extension-lock"] = ".extensions.lock", binding = ".binding.json"
}

function load(target)
    local project = target:rule("@addon/xumi/project")
    local rule = project and "@addon/xumi/project" or "@addon/xumi/build"
    local format = target:extraconf("rules", rule, "format") or "sv"
    local paired = target:extraconf("rules", rule, "map")
    if paired then
        assert(project and (format == "sv" or format == "verilog"),
               "map = true needs a Xumi project with sv or verilog output")
        target:data_set("xumi.map", true)
    end
    if project then
        local formats = {"sv", "verilog", "rtlil", "gates", "ir", "signature", "timing", "map", "netmap"}
        assert(table.contains(formats, format), "unsupported Xumi project format: %s", format)
        target:data_set("xumi.plan", paired or format == "map" or format == "netmap")
    end
    assert(extensions[format], "unknown Xumi output format: %s", format)
    assert(target:is_binary(), "use the default binary kind and select the output with {format = '%s'}", format)
    target:data_set("xumi.emit", format == "verilog" and "v" or format)
    if not target:get("extension") then
        target:set("extension", extensions[format])
    end
    target:set("toolchains", "@addon/xumi/xumi")
    local program = target:get("toolset.xumi")
    if program then
        target:set("toolset", "ld", "xumi@" .. program)
    end
end

function _roots(target)
    local roots = {}
    for _, dirs in ipairs((target:get_from("includedirs", "*"))) do
        table.join2(roots, dirs)
    end
    return table.unique(roots)
end

-- A new index in another root can turn a valid import into an ambiguity.
-- Watch missing candidates as well as the files reported by the compiler.
function _watch(info, filename)
    if os.exists(filename) or os.islink(filename) then
        table.insert(info.files, filename)
    else
        table.insert(info.missing, filename)
    end
end

function _watch_library(info, roots, key)
    local suffix = key:replace(".", "/", {plain = true}) .. ".xum"
    for _, root in ipairs(roots) do
        _watch(info, path.join(root, suffix))
    end
end

-- Xmake before 3.1.3 reports whole seconds. Disambiguate only inputs
-- sharing the output timestamp, so a rapid edit cannot reuse stale RTL.
function _values(program, argv, files, mtime)
    local values = {program, argv}
    if mtime % 1 == 0 then
        for _, file in ipairs(files) do
            if os.mtime(file) == mtime and os.isfile(file) then
                table.insert(values, file)
                table.insert(values, hash.xxhash128(file))
            end
        end
    end
    return values
end

-- Track both outputs, using the same coarse-time disambiguation as for inputs.
function _pair_stamp(file)
    local mtime = os.mtime(file)
    if mtime % 1 == 0 then
        return hash.xxhash128(file)
    end
    return string.format("%.9f:%d", mtime, os.filesize(file))
end

function _changed(info, targetfile, program, argv)
    if not info or not os.isfile(targetfile) then
        return true
    end
    if info.pair then
        local mapfile = targetfile .. ".map.json"
        if not os.isfile(mapfile) or os.islink(mapfile) or os.islink(targetfile)
            or _pair_stamp(mapfile) ~= info.pair.map or _pair_stamp(targetfile) ~= info.pair.rtl then
            return true
        end
    end
    local mtime = os.mtime(targetfile)
    local values = _values(program, argv, info.files, mtime)
    if depend.is_changed(info, {lastmtime = mtime, values = values}) then
        return true
    end
    for _, filename in ipairs(info.missing) do
        if os.exists(filename) or os.islink(filename) then
            return true
        end
    end
end

function _dependencies(target, linker, files, roots, info)
    local emit = target:data("xumi.emit")
    if emit ~= "extension-lock" then
        local graph
        if emit == "sources" or emit == "source-graph" then
            graph = json.loadfile(target:targetfile())
        else
            local program, argv = linker:linkargv(files, nil, {roots = roots, emit = "source-graph"})
            graph = json.decode((os.iorunv(program, argv)))
        end
        for _, input in ipairs(graph.files) do
            table.insert(info.files, input.path)
        end
        for _, binding in ipairs(graph.bindings) do
            _watch_library(info, roots, binding.key)
        end
        table.join2(info.files, target:values("xumi.extension_lock"))
    end
    local lock
    if emit == "extension-lock" then
        lock = json.loadfile(target:targetfile())
    elseif target:values("xumi.extensions") then
        local program, argv = linker:linkargv({}, nil, {emit = "extension-lock"})
        lock = json.decode((os.iorunv(program, argv)))
    end
    if lock then
        for _, pkg in pairs(lock.packages) do
            for filename in pairs(pkg.files) do
                table.insert(info.files, path.join(pkg.path, filename))
            end
        end
    end
end

function _project_dependencies(target, linker, files, info, paired)
    -- Each package reports files relative to the root manifest, including
    -- subordinate manifests, tests, memory images and extension data.
    local program, argv = linker:linkargv(files, nil, {inputs = true})
    local report = json.decode((os.iorunv(program, argv)))
    if target:data("xumi.plan") then
        local emit = target:data("xumi.emit")
        assert(report.format == "xumi-project-plan-v1" and type(report.identity) == "string"
               and table.contains(report.artifacts, emit), "unsupported Xumi project plan for %s", emit)
    end
    local base = path.directory(path.absolute(files[1]))
    for _, unit in pairs(report.inputs) do
        for file in pairs(unit.sha256) do
            table.insert(info.files, path.absolute(file, base))
        end
    end
    if report.absent then
        for _, file in ipairs(report.absent) do
            _watch(info, file)
        end
    else
        for _, scope in ipairs(report.design.scopes) do
            for key in pairs(scope.libraries) do
                _watch_library(info, scope.library_roots, key)
            end
        end
    end
    _watch(info, report.design.lockfile)
    local output = path.absolute(target:targetfile())
    local sidecar = paired and (output .. ".map.json")
    for _, file in ipairs(table.join(info.files, info.missing)) do
        local input = path.absolute(file)
        assert(input ~= output and input ~= sidecar, "Xumi output would overwrite project input: %s", file)
    end
    return report.identity
end

-- Only remove a sidecar produced by a successful build of this target.
function _remove_map(rtl, pair)
    local map = rtl .. ".map.json"
    if pair and pair.path == path.absolute(map) and os.isfile(map)
        and not os.islink(map) and _pair_stamp(map) == pair.map then
        os.rm(map)
    end
end

function build(target, opt)
    local files = target:sourcefiles()
    local linker = target:linker()
    local targetfile = target:targetfile()
    local dependfile = path.normalize(target:dependfile(targetfile))
    local options = {roots = _roots(target)}
    local program, argv = linker:linkargv(files, targetfile, options)
    local dryrun = option.get("dry-run")
    local previous = not dryrun and depend.load(dependfile)
    if not dryrun and not target:is_rebuilt() and not _changed(previous, targetfile, program, argv) then
        return
    end
    progress.show(opt.progress, "${color.build.target}compiling.xumi %s", path.filename(targetfile))
    if dryrun then
        os.vexecv(program, argv, {dryrun = true})
        return
    end
    local info = {files = table.join(program, files), missing = {}}
    local project = target:rule("@addon/xumi/project")
    local oldpair = previous and previous.pair
    if project then
        options.identity = _project_dependencies(target, linker, files, info, target:data("xumi.map") or oldpair)
    end
    assert(linker:link(files, targetfile, options))
    if not project then
        _dependencies(target, linker, files, options.roots, info)
    end
    info.files = table.unique(info.files)
    info.missing = table.unique(info.missing)
    if target:data("xumi.map") then
        local map = targetfile .. ".map.json"
        info.pair = {path = path.absolute(map), rtl = _pair_stamp(targetfile), map = _pair_stamp(map)}
    elseif oldpair then
        _remove_map(targetfile, oldpair)
    end
    info.values = _values(program, argv, info.files, os.mtime(targetfile))
    depend.save(info, dependfile)
end

function clean(target)
    local rtl = target:targetfile()
    local info = depend.load(path.normalize(target:dependfile(rtl)))
    _remove_map(rtl, info and info.pair)
end

function run(target)
    import("private.action.run.runenvs")
    local args = table.wrap(option.get("arguments") or target:get("runargs"))
    local project = target:rule("@addon/xumi/project")
    if not project then
        assert(target:data("xumi.emit") ~= "extension-lock", "an extension lock has no design to simulate")
        assert(table.contains(args, "--sim") or table.contains(args, "--events"),
               "use xmake run %s --sim VECTORS.jsonl or --events EVENTS.jsonl", target:name())
    end
    local program, argv = target:linker():linkargv(target:sourcefiles(), nil, {roots = _roots(target), run = true, emit = "sim"})
    -- A custom run directory affects the vector paths, not the design inputs.
    local rundir = option.get("workdir") or target:get("rundir")
    if rundir then
        local paths = {["--lib"] = true, ["--library-root"] = true, ["--extension"] = true,
                       ["--extension-lock"] = true, ["--timing"] = true}
        local top = project and 2 or 1
        for i, arg in ipairs(argv) do
            if i == top or paths[argv[i - 1]] then
                argv[i] = path.absolute(arg)
            end
        end
    end
    local addenvs, setenvs = runenvs.make(target)
    os.vexecv(program, table.join(argv, args), {curdir = rundir, addenvs = addenvs, setenvs = setenvs})
end
