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
-- @file        find_xumi.lua
--

import("lib.detect.find_program")
import("lib.detect.find_programver")

function main(opt)
    opt = opt or {}
    local program = find_program(opt.program or "xumi", opt)
    local version
    if program and opt.version then
        version = find_programver(program, opt)
    end
    return program, version
end
