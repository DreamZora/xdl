"""Regression checks for the public resource report CLI."""

import os


COMPILER = os.environ.get("XUMI_COMPILER", "target/release/xumi")
RAM = "examples/storage/ram.xum"
ROM = "examples/storage/rom.xum"
MAC = ["examples/mac/Mac2.xum", "--lib", "examples/mac/Mac1.xum", "--lib", "examples/mac/Mul8.xum"]
RELAY = ["examples/stage8c/Relay.xum", "--lib", "examples/stage8c/Consumer.xum",
         "--lib", "examples/stage8c/Producer.xum", "--lib", "examples/storage/async_fifo.xum"]
ALL = ["--synth", "all"]
