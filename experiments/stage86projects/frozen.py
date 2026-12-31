"""Keep original filename and content identities for the Capture measurements."""
from ..holdout import original
from . import WORKSPACE as CURRENT

WORKSPACE = original(CURRENT)
HERE = WORKSPACE.parent
LEAF = "measure/lib/signal/Threshold.xdl"
