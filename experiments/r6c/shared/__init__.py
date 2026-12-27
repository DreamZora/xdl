"""SharedRam pin widths. An accepted bus beat can wait for a later grant."""
from ...interconnect.model import DEVICE, MASTER as LITE
from .. import MASTER, SLAVE

BASE, SIZE = 0x80004000, 1024
DEBUG = dict(c_req=1, d_req=1, grant=1, grant_dma=1, grant_write=1, grant_addr=32,
             grant_last=1, grant_error=1, wr_fire=1, wr_data=32, wr_strb=4, rd_fire=1, rd_data=32)
INPUTS = dict(rst=1, scan=1, scan_addr=8, inject=1)
OUTPUTS = dict(probe=32) | DEBUG
for prefix, initiator, target in (("c_", LITE, DEVICE), ("d_", MASTER, SLAVE)):
    INPUTS.update({prefix+k: width for k, width in initiator.items()})
    OUTPUTS.update({prefix+k: width for k, width in target.items()})
