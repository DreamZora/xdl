import unittest

from .oracle import BASE, Request, execute, tasks, vectors


class EndpointTest(unittest.TestCase):
    def test_byte_routing_and_read_clear(self):
        data = bytearray.fromhex("11223344")
        self.assertEqual(execute(data, Request(BASE+1, 1, 0, 2, 0xDEADBEEF)), (0, 0, 1))
        self.assertEqual(execute(data, Request(BASE+1, 0, 0, 2)), (0, 0xBE00, 0))
        self.assertEqual(execute(data, Request(BASE+2, 0, 1, 12)), (0, 0x44330000, 0))
        self.assertEqual(execute(data, Request(BASE+4)), (0, 0x4433BE11, 1))
        self.assertEqual(data, bytes(4))

    def test_malformed_access_never_writes(self):
        data = bytearray(b"abcd")
        for req in (Request(BASE+1, 1), Request(BASE, 1, 3), Request(BASE, 1, 2, 7),
                    Request(BASE+4, 1), Request(BASE+8, 1)):
            self.assertEqual(execute(data, req), (1, 0, 0))
            self.assertEqual(data, b"abcd")

    def test_schedule(self):
        rows = list(vectors())
        self.assertEqual(len(list(tasks())), 1033)
        accepted = completed = cancelled = invalid = effects = 0
        for i, (p, after, before) in enumerate(rows):
            if p["rst"]:
                cancelled += int(i > 0)
                if i:
                    self.assertTrue(before["rsp_valid"] and p["rsp_ready"])
                self.assertTrue(after["req_ready"] and not after["rsp_valid"])
                self.assertEqual(after["effects"], 0)
                continue
            if p["req_valid"] and before["req_ready"]:
                accepted += 1
                self.assertTrue(after["rsp_valid"])
                invalid += after["rsp_error"]
                effects += after["effects"] - before["effects"]
            if before["rsp_valid"] and p["rsp_ready"]:
                completed += 1
            if before["rsp_valid"] and not p["rsp_ready"]:
                self.assertEqual(after, before)
                self.assertEqual(p, dict(rows[i+1][0], rsp_ready=0, rst=0))
        self.assertEqual((accepted, completed, cancelled), (1033, 1031, 2))
        self.assertEqual((invalid, effects), (1011, 13))
