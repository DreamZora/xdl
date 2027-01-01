# Xumi addon for Xmake

Use Xmake 3.1.1 or newer. Put the matching `xumi` executable on `PATH` or
set `XUMI` to its absolute path. The addon contains Lua rules and a Blink
template, not the compiler.

Install from the Xumi repository root:

```sh
xmake addon --install ./integrations/xmake
```

Or, for a release that includes `xumi-xmake-addon.tar.gz`, check the archive
against the release's trusted `SHA256SUMS` and install the extracted directory:

```sh
tar -xzf xumi-xmake-addon.tar.gz
xmake addon --install ./xumi-xmake-addon
```

In a separate project, add the rule explicitly. Use the standard binary
target kind (the default). The rule selects the output format and suffix:

```lua
target("core")
    add_rules("@addon/xumi/build", {format = "verilog"})
    add_files("top.xum", {top = true})
    add_files("modules/*.xum", "board.xumt")
    add_includedirs("libs")
    add_values("xumi.params", "W=16")
```

One source needs no top marker. With multiple modules mark exactly one top.
Xmake schedules independent targets in parallel; Xumi elaborates each design
as a whole. Use one target per output. The rule accepts:

- `sv` (default), `verilog`, `rtlil`, `gates`: SystemVerilog, Verilog,
  word-level RTLIL and gate-level RTLIL (`.sv`, `.v`, `.il`, `.gates.il`).
- `ir`, `verification`, `signature`, `timing`, `map`, `netmap`: JSON reports.
  `sources` and `source-graph` inspect inputs without parameters or timing.
- `binding` and physical RTL: use `add_values("xumi.extensions", "devices/lab")`,
  `set_values("xumi.device", "lab")` and, when needed,
  `add_values("xumi.select", "package.binding")`. Check a lock with
  `set_values("xumi.extension_lock", "device.lock")`. To create one, use
  `format = "extension-lock"` and the extension directories without sources.

## Existing Xumi projects

```lua
target("board")
    add_rules("@addon/xumi/project", {format = "rtlil"})
    add_files("hardware/xumi.toml")
    set_values("xumi.config", "wide") -- optional named configuration
    set_values("xumi.locked", true)   -- require an existing lock
```

Keep sources, parameters, library roots and tests in the manifest. Enable
`xumi.events` for explicit clock levels. Each changed project must pass its
declared tests before Xmake publishes the new artifact. The existing `sv`,
`verilog`, `rtlil`, `gates`, `ir`, `signature` and `timing` targets still use
`project --inputs` for dependency discovery.

To build the RTL and its single-language map together, use a compiler with
`project --plan` and `project --map`:

```lua
target("trace")
    add_rules("@addon/xumi/project", {format = "sv", map = true})
    add_files("hardware/xumi.toml")
    set_values("xumi.config", "wide")
```

This target produces `trace.sv` and `trace.sv.map.json`. Select `verilog` for
the corresponding `.v` pair. Removing either file rebuilds the pair; a
failed test keeps the previous files. To request only a complete mapping,
use `format = "map"` for both RTL dialects or `format = "netmap"` to also
include both direct netlists. All three modes use the selected configuration's
project plan.

## Run a simulation

After installing the addon, try the Blink template:

```sh
xmake create -l xumi led-blink
cd led-blink
xmake
xmake run led-blink
```

The design blinks at 2 Hz from a 50 MHz clock. The template uses
`set_runargs("-P", "CLK_HZ=12", "--sim", "tests/blink.jsonl")` to check one
period in six cycles after reset. Put simulation-only `-P` overrides in
`set_runargs`: Xmake reserves `-P` on the command line for the project directory.

For other designs, `xmake run core --sim vectors.jsonl` or
`xmake run core --events events.jsonl` replaces the default run arguments.
`xmake run board` replays the tests declared in the Xumi manifest.

## Test from the Xumi checkout

Run `xmake lua integrations/xmake/tests/test.lua` from the Xumi repository root
for source, library, manifest and simulation checks in a temporary registry.
Pass an extracted addon directory as the final argument to test a release.
The optional example under `integrations/xmake/tests/` uses a local repository:
run `xmake -y` there to build all four hardware formats from the same two modules.

The addon retains its [Apache-2.0 license](LICENSE) and [notice](NOTICE).
