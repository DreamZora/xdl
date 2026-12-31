"""Split instruction/data cache regression. One local request per aligned word."""

SOURCES = ["examples/r7/WordCache.xum", "examples/r7/CacheLine.xum"]
ARCHIVED_SOURCES = ["examples/r7/WordCache.xdl", "examples/r7/CacheLine.xdl"]
GRAPH = {"WordCache": dict(i0="CacheLine", i1="CacheLine", d0="CacheLine", d1="CacheLine"), "CacheLine": {}}
HOST = dict(req_valid=1, fetch=1, addr=32, write_en=1, req_data=32, rsp_ready=1)
DEVICE = dict(req_ready=1, rsp_valid=1, rsp_error=1, rsp_data=32)
INPUTS = dict(rst=1, i_on=1, d_on=1, cache_dma=1, clean=1, invalidate=1) | HOST | {"m_"+k: v for k, v in DEVICE.items()}
OUTPUTS = DEVICE | {"m_"+k: v for k, v in HOST.items()}
ROM = 0x80000000
RAM = 0x80004000
