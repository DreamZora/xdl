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
-- @file        xmake.lua
--

toolchain("xumi")
    set_kind("standalone")
    set_description("Xumi hardware description language compiler")
    set_homepage("https://github.com/DreamZora/xumi")
    on_load(function (toolchain)
        -- Xumi consumes the whole design in the final build step.
        toolchain:set("toolset", "ld", "xumi@" .. (os.getenv("XUMI") or "xumi"))
    end)
