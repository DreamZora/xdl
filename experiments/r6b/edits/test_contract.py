import unittest

from . import CPU, NEW, OLD, binding_error, broken_binding, interface, swap


class TestSwitch(unittest.TestCase):
    def test_same_signature_despite_new_origin(self):
        def signature(core, *, edge="rising", width=32):
            return interface(dict(signature=dict(module=core, source=core+".xdl",
                inputs=dict(address=dict(at=core, width=width)), outputs={},
                domains=dict(default=dict(at=core, edge=edge)))))
        self.assertEqual(signature(OLD), signature(NEW))
        self.assertNotEqual(signature(OLD), signature(NEW, edge="falling"))
        self.assertNotEqual(signature(OLD), signature(NEW, width=31))

    def test_only_the_cpu_changes(self):
        def source(core):
            return {core+".xdl": "unit", "CoreAxi.xdl": f"inst cpu = {core}(",
                    "code.hex": "00", "data.hex": "44"}

        def graph(core, child="IrqCsr"):
            return dict(NativeMcu=dict(board="Mcu"), Mcu=dict(soc="CoreFabric"),
                        CoreFabric=dict(core="CoreAxi"), CoreAxi=dict(cpu=core),
                        **{core: dict(csr=child), child: {}})

        a, b = source(OLD), source(NEW)
        self.assertEqual(swap("axi", a, b, graph(OLD), graph(NEW))["modified"], ["CoreAxi.xdl"])
        for drift in ({"code.hex": "000"}, {"CoreAxi.xdl": "unrelated"}, {"Leaf.xdl": "extra"}):
            with self.assertRaises(ValueError):
                swap("axi", a, b | drift, graph(OLD), graph(NEW))
        with self.assertRaises(ValueError):
            swap("axi", a, b, graph(OLD), graph(NEW, "OtherCsr"))

    def test_no_cached_definition_after_removal(self):
        wrapper = "CoreAhb.xdl"
        files = broken_binding({wrapper: f"inst cpu = {NEW}("}, "ahb", NEW, "missing")
        where = dict(file=wrapper, line=1, column=12, end_column=12+len(OLD))
        failure = dict(code="E_MODULE", instance=CPU, event=None, primary=where, secondary=None)
        answer = dict(ok=False, diagnostic=failure)
        binding_error(answer, files, "ahb", NEW, "missing")
        for bad in (dict(trace=[]), dict(artifacts={}), dict(diagnostic=failure | dict(instance="Mcu"))):
            with self.assertRaises(ValueError):
                binding_error(answer | bad, files, "ahb", NEW, "missing")
        with self.assertRaises(ValueError):
            binding_error(answer, files | {OLD+".xdl": "still here"}, "ahb", NEW, "missing")


class TestFlush(unittest.TestCase):
    def test_requires_matching_prefix_and_failure_edge(self):
        from .faults import mismatch

        rows = [({"rst": 1}, {"retire": 0}, None), ({"rst": 0}, {"retire": 0}, {"retire": 0})]
        prefix = [dict(sample=1, before=None, after=rows[0][1])]
        event = dict(kind="sample", index=2, phase="after", inputs=rows[1][0], signal="retire",
                     expected=0, actual=1)
        diag = dict(code="E_MISMATCH", instance="NativeMcu", event=event, primary={})
        reply = dict(ok=False, diagnostic=diag, trace=prefix)
        mismatch(reply, rows, "NativeMcu", "retire", 1, 2)
        for bad in (dict(trace=[]), dict(artifacts={}), dict(ok=True)):
            with self.assertRaises(ValueError):
                mismatch(reply | bad, rows, "NativeMcu", "retire", 1, 2)
        for bad in (dict(index=1), dict(phase="before"), dict(actual=0), dict(signal="pc")):
            diag["event"] = event | bad
            with self.assertRaises(ValueError):
                mismatch(reply, rows, "NativeMcu", "retire", 1, 2)
