"""Compare a single source edit with the legacy and explicitly listed F74 forms."""
from .baseline import HERE


def designs(n):
    chain = (HERE / 'Trial.xdl').read_text()
    yield 'chain', chain
    collected = (HERE / 'collected.xdl').read_text()
    yield 'collect', collected
    if n == 64:
        lanes = ', '.join(f'lane[{i}]' for i in range(n))
        yield 'listed', collected.replace('array_collect(Bytes, lane)', 'array_of(Bytes, ' + lanes + ')')
