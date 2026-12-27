"""Transaction-level coroutine. All state advances from the sampled handshake."""
from . import OUTPUTS, RAM, ROM


class Cache:
    def __init__(self):
        self.lines = {}
        self.dirty = set()
        self.process = self._serve()
        self.out = next(self.process)

    def step(self, pins):
        before = self.out
        if pins["rst"]:
            self.__init__()
        else:
            self.out = self.process.send(pins)
        return pins, self.out, before

    @staticmethod
    def _transfer(op, addr, value=0):
        request = dict(m_req_valid=1, m_addr=addr, m_req_data=value,
                       m_fetch=int(op == "F"), m_write_en=int(op == "W"))
        while not (yield _view(**request))["m_req_ready"]:
            pass
        while True:
            reply = yield _view(m_rsp_ready=1)
            if reply["m_rsp_valid"]:
                if reply["m_rsp_error"]:
                    raise OSError("target error")
                return reply["m_rsp_data"]

    def _writeback(self, slot):
        if slot in self.dirty:
            base, words = self.lines[slot]
            for i, value in enumerate(words):
                yield from self._transfer("W", base + i*4, value)
            self.dirty.remove(slot)

    def _access(self, pins):
        addr = pins["addr"]
        op = "F" if pins["fetch"] else "W" if pins["write_en"] else "R"
        base, word = addr & ~15, (addr % 16)//4
        bank = (addr//16 ^ addr//64) % 2
        offset = addr - RAM
        shared = 64 <= offset < 320 or 512 <= offset < 768
        if op == "F":
            cached = pins["i_on"] and ROM <= addr < ROM+1024
        else:
            cached = pins["d_on"] and 0 <= offset < 1008 and (pins["cache_dma"] or not shared)
        if not cached:
            if pins["clean"]:
                for i in range(2):
                    yield from self._writeback(("R", i))
            value = yield from self._transfer(op, addr, pins["req_data"] if op == "W" else 0)
            if pins["invalidate"]:
                for i in range(2):
                    self.lines.pop(("R", i), None)
                    self.dirty.discard(("R", i))
            return value
        slot = ("F" if op == "F" else "R"), bank
        if slot not in self.lines or self.lines[slot][0] != base:
            yield from self._writeback(slot)
            words = []
            for i in range(4):
                words.append((yield from self._transfer(slot[0], base + i*4)))
            self.lines[slot] = base, words
        if op == "W":
            self.lines[slot][1][word] = pins["req_data"]
            self.dirty.add(slot)
        return self.lines[slot][1][word]

    def _serve(self):
        while True:
            request = yield _view(req_ready=1)
            if not request["req_valid"]:
                continue
            if request["addr"] % 4 or request["fetch"] and request["write_en"]:
                raise ValueError("expected aligned word or instruction read")
            try:
                result = yield from self._access(request)
                reply = _view(rsp_valid=1, rsp_data=0 if request["write_en"] else result)
            except OSError:
                reply = _view(rsp_valid=1, rsp_error=1)
            while not (yield reply)["rsp_ready"]:
                pass


def _view(**signals):
    return dict.fromkeys(OUTPUTS, 0) | signals
