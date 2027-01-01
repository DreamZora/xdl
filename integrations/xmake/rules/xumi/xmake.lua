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

rule("build")
    set_extensions(".xum", ".xumt")
    on_load(function (target)
        import("@self.design")
        design.load(target)
    end)
    on_build(function (target, opt)
        import("@self.design")
        design.build(target, opt)
    end)
    on_run(function (target)
        import("@self.design")
        design.run(target)
    end)

-- Only consume TOML files when the caller selects a manifest build.
rule("project")
    add_deps("@self/build")
    set_extensions(".toml")
    before_clean(function (target)
        import("@self.design")
        design.clean(target)
    end)
