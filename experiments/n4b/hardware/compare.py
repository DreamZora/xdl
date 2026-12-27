"""Compare the two exporters for all four shared-memory firmware images."""
from ...n4a.hardware.compare import main
from ..generate import materialize
from .__main__ import PROFILES

if __name__ == "__main__":
    main(PROFILES, lambda stage, profile: materialize(stage, profile)[2])
