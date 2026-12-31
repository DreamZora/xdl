"""iCE40 RAM references: select the original lock independently of the candidate."""
from .evidence import read_json

# First commits where 54ram, 60ram and 64ram all describe the same extension.
RAM_1_0_0 = "06f3c4ecde4f923df2a3f2de6dcaf942ac5b0d5a73fa97cabd80438edf9adb2b"
RAM_1_1_0 = "01d1a7d2420460495817dea0fa8afbf85b48051d3ffe59935ab2b6ad5ef87f86"
RAM_1_1_1 = "8dbafe5a3d8c885f1f95ce94d8b6dea44f99bc579587998eb2a7d118bfca97ba"


def approved_package():
    """Identity for current mapping checks; never use it as an old run's identity."""
    lock = read_json(RAM_1_1_1, "experiments/stage54ram/results.json")["extensions"]
    return lock["packages"]["ice40.ram"]
