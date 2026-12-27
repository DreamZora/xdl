"""Dual-domain sample acquisition and coherent host snapshots."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE/"project"
INPUTS = dict(sensor_clk=1, host_clk=1, rst_n=1, sample_valid=1, slot=3, lanes=2, reading=16,
              enable=1, query=1, query_slot=3, take=1)
OUTPUTS = dict(sample_ready=1, applied=1, updated_slot=3, updated_lanes=2, updated_value=16,
               query_ready=1, reply_valid=1, reply_slot=3, reply_lanes=2, reply_value=16)
