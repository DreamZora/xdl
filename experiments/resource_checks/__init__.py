"""Regression checks for the public resource report CLI."""

import os


COMPILER = os.environ.get("XDL_COMPILER", "target/release/xdl")
RAM = "examples/storage/ram.xdl"
ROM = "examples/storage/rom.xdl"
MAC = ["examples/mac/Mac2.xdl", "--lib", "examples/mac/Mac1.xdl", "--lib", "examples/mac/Mul8.xdl"]
RELAY = ["examples/stage8c/Relay.xdl", "--lib", "examples/stage8c/Consumer.xdl",
         "--lib", "examples/stage8c/Producer.xdl", "--lib", "examples/storage/async_fifo.xdl"]
ALL = ["--synth", "all"]
