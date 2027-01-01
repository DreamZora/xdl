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
-- Adapted for the Xumi toolchain and source formats.
-- @author      Zmmfly
-- @file        xumi.lua
--

import("core.base.json")

-- Xumi takes a single top followed by explicit module inputs. A glob never
-- determines which module is the root of a multi-file design.
function _sources(target, files)
    local modules, timings = {}, {}
    local top
    for _, file in ipairs(files) do
        if path.extension(file) == ".xumt" then
            table.join2(timings, {"--timing", file})
        else
            assert(path.extension(file) == ".xum", "unexpected Xumi input: %s", file)
            local config = target:fileconfig(file)
            if config and config.top then
                assert(not top, "multiple Xumi tops for %s: %s and %s", target:name(), top, file)
                top = file
            end
            table.insert(modules, file)
        end
    end
    if #modules == 1 then
        top = modules[1]
    end
    assert(top, 'target %s needs one top; use add_files("top.xum", {top = true})', target:name())
    local argv = {top}
    for _, file in ipairs(modules) do
        if file ~= top then
            table.join2(argv, {"--lib", file})
        end
    end
    return argv, timings
end

function _project_argv(target, files, targetfile, opt)
    assert(#files == 1 and path.extension(files[1]) == ".toml",
           "target %s needs one Xumi manifest; declare its sources in the manifest", target:name())
    local argv = {"project", files[1]}
    local config = target:values("xumi.config")
    if config then
        table.join2(argv, {"--config", config})
    end
    if target:values("xumi.locked") then
        table.insert(argv, "--locked")
    end
    for _, dir in ipairs(target:values("xumi.extensions")) do
        table.join2(argv, {"--extension", dir})
    end
    if opt.inputs then
        table.insert(argv, target:data("xumi.plan") and "--plan" or "--inputs")
    else
        if target:values("xumi.events") then
            table.insert(argv, "--events")
        end
        if not opt.run then
            table.join2(argv, {"--emit", target:data("xumi.emit")})
            if target:data("xumi.map") then
                table.join2(argv, {"--map", "-o", targetfile})
            end
        end
    end
    return argv
end

function linkargv(self, files, targetkind, targetfile, flags, opt)
    local target = opt.target
    if target:rule("@addon/xumi/project") then
        return self:program(), _project_argv(target, files, targetfile, opt)
    end
    local emit = opt.emit or target:data("xumi.emit")
    local argv, timings = {}, {}
    if emit ~= "extension-lock" then
        argv, timings = _sources(target, files)
        for _, root in ipairs(opt.roots) do
            table.join2(argv, {"--library-root", root})
        end
    end
    for _, dir in ipairs(target:values("xumi.extensions")) do
        table.join2(argv, {"--extension", dir})
    end
    local lock = target:values("xumi.extension_lock")
    if lock and emit ~= "extension-lock" then
        table.join2(argv, {"--extension-lock", lock})
    end
    if emit ~= "extension-lock" and emit ~= "sources" and emit ~= "source-graph" then
        for _, param in ipairs(target:values("xumi.params")) do
            table.join2(argv, {"-P", param})
        end
        table.join2(argv, timings)
        local device = target:values("xumi.device")
        if device then
            table.join2(argv, {"--device", device})
        end
        for _, binding in ipairs(target:values("xumi.select")) do
            table.join2(argv, {"--select", binding})
        end
    end
    if not opt.run then
        table.join2(argv, {"--emit", emit})
    end
    if targetfile then
        table.join2(argv, {"-o", targetfile})
    end
    return self:program(), argv
end

-- Xumi creates a new pair or returns an error without publishing one.
-- Replace the RTL last so a failed final rename only needs to undo the map.
function _link_pair(self, files, targetfile, opt)
    local map = targetfile .. ".map.json"
    for _, file in ipairs({targetfile, map}) do
        assert(not os.islink(file) and (not os.exists(file) or os.isfile(file)),
               "expected a regular Xumi output: %s", file)
    end
    local tmp = path.join(path.directory(targetfile), path.filename(os.tmpfile()))
    local argv = _project_argv(opt.target, files, tmp, opt)
    local backup = tmp .. ".previous"
    local replaced = false
    try {
        function ()
            os.vexecv(self:program(), argv, {stdout = tmp .. ".receipt"})
            local receipt = json.loadfile(tmp .. ".receipt")
            assert(receipt.identity == opt.identity, "Xumi project changed during build: %s", files[1])
            if os.isfile(map) then
                os.mv(map, backup)
            end
            os.mv(tmp .. ".map.json", map)
            replaced = true
            os.mv(tmp, targetfile)
        end,
        finally {
            function (ok, errors)
                os.tryrm(tmp .. ".receipt")
                if not ok then
                    os.tryrm(tmp)
                    os.tryrm(tmp .. ".map.json")
                    if replaced then
                        os.rm(map)
                    end
                    if os.isfile(backup) then
                        os.mv(backup, map)
                    end
                    raise(errors)
                end
                os.tryrm(backup)
            end
        }
    }
end

function link(self, files, targetkind, targetfile, flags, opt)
    os.mkdir(path.directory(targetfile))
    if opt.target:data("xumi.map") then
        return _link_pair(self, files, targetfile, opt)
    end
    local program, argv = linkargv(self, files, targetkind, targetfile, flags, opt)
    if opt.target:rule("@addon/xumi/project") then
        -- Project mode streams its artifact to stdout. Never replace a working
        -- output when one of the declared tests or a lock check fails.
        local tmp = path.join(path.directory(targetfile), path.filename(os.tmpfile()))
        local status, errors = os.vexecv(program, argv, {stdout = tmp, try = true})
        if status ~= 0 then
            os.tryrm(tmp)
            raise("Xumi project %s failed: %s", files[1], errors or status)
        end
        os.mv(tmp, targetfile)
    else
        os.vexecv(program, argv)
    end
end
