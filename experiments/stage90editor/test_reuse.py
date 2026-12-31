"""Replay real stdio edits with fresh and reused compiler sessions."""
from contextlib import ExitStack
import json
import os
import unittest

from ..editor import test_server
from ..editor.test_server import span
from ..stage31editor import test_images
from ..stage47e import test_navigation, test_rename
from . import test_capture, test_packages


def replay(case, scenario, mode):
    """Keep each fixture's own assertions, then compare every LSP reply in order."""
    replies = []

    class Client(case):
        def start(self, *args, **kwargs):
            super().start("--compiler-session", mode, *args, **kwargs)

        def receive(self):
            reply = super().receive()
            # The fixtures have distinct temporary directories. Match both
            # URI fields and native paths in messages, preserving suffixes.
            row = json.dumps(reply, ensure_ascii=False, sort_keys=True)
            replies.append(row.replace(self.root.as_uri(), "file://<root>").replace(str(self.root), "<root>"))
            return reply

    client = Client()
    with ExitStack() as stack:
        stack.callback(client.doCleanups)
        client.setUp()
        stack.callback(client.tearDown)
        scenario(client)
    return replies


def switch_roots(client):
    """Resolve the same shared import through A, A+B, B, then A in one service."""
    for package in ("low", "high"):
        client.scope(package, "srcroot", "other")
    other = client.root / "other/basic/ops.xum"
    other.parent.mkdir(parents=True)
    second = other.with_name("Add.xum")
    second.write_bytes(client.add.read_bytes())
    index = client.index.read_text()
    leaf = client.leaf.as_uri()
    position = dict(textDocument=dict(uri=leaf), position=dict(line=3, character=21))
    client.begin()
    client.clean()
    client.open(leaf, client.leaf.read_text())
    client.clean()
    client.definition()

    client.open(other.as_uri(), index)
    issue, = client.refresh()[leaf]["diagnostics"]
    client.assertEqual((issue["code"], issue["range"]), ("E_LIBRARY", span(0, 7, 16)))
    client.send("textDocument/definition", position, id=7)
    refusal = client.receive()
    client.assertEqual((refusal["id"], refusal["error"]["code"]), (7, -32602))
    client.assertIn("E_LIBRARY", refusal["error"]["message"])
    client.assertNotIn("result", refusal)

    # Explicitly trigger refresh after moving the on-disk candidate out of
    # scope. The only remaining index lives in the editor's unsaved buffer.
    client.index.unlink()
    client.change(leaf, 2, dict(text=client.leaf.read_text()))
    client.assertEqual(client.clean()[leaf]["version"], 2)
    target = client.request("textDocument/definition", **position)
    client.assertEqual(target, dict(uri=second.as_uri(), range=span(0, 7, 10)))
    client.open(second.as_uri(), second.read_text().replace("+& b", "+& missing"))
    error, = client.refresh()[second.as_uri()]["diagnostics"]
    client.assertEqual((error["code"], error["range"], error["data"]["instance"]),
                       ("E_NAME", span(1, 22, 29), "PipeAdd.narrow.op.add.cell"))
    client.close(second.as_uri())
    client.clean()
    client.index.write_text(index)
    client.close(other.as_uri())
    client.clean()
    client.definition()
    client.shutdown()
    client.assertFalse(other.exists())
    client.assertEqual(second.read_bytes(), client.add.read_bytes())


@unittest.skipUnless(os.name == "posix", "reusing the compiler requires POSIX pipes")
class Reuse(unittest.TestCase):
    def compare(self, case, *scenarios):
        for scenario in scenarios:
            with self.subTest(scenario=scenario.__name__):
                expected = replay(case, scenario, "process")
                self.assertTrue(expected)
                for mode in ("snapshot", "persistent"):
                    with self.subTest(mode=mode):
                        replies = replay(case, scenario, mode)
                        self.assertEqual(len(replies), len(expected))
                        for i, (actual, reference) in enumerate(zip(replies, expected), 1):
                            self.assertEqual(actual, reference, f"LSP reply {i}")

    def test_package_scopes_and_lock(self):
        case = test_packages.Packages
        self.compare(case, case.test_low_cannot_borrow_high_root,
                     case.test_same_key_different_origins_even_with_identical_bytes,
                     case.test_unsaved_leaf_diagnostic_and_repair,
                     case.test_pinned_leaf_edit_blocks_rename_until_restored)

    def test_change_root_and_navigate(self):
        self.compare(test_packages.Packages, switch_roots)

    def test_private_images(self):
        case = test_capture.Capture
        self.compare(case, case.test_bad_private_image_and_close, case.test_cannot_borrow_sibling_image,
                     case.test_cannot_borrow_sibling_directory)
        images = test_images.ProjectImages
        self.compare(images, images.test_live_image_ranges_and_related_init,
                     images.test_unsaved_init_and_image_close_restore_disk)

    def test_cross_file_navigation_and_rename(self):
        nav = test_navigation.Navigation
        self.compare(nav, nav.test_cross_file_and_local_identity_in_overlays)
        case = test_rename.Rename
        self.compare(case, case.test_alias_then_cross_file_member_versions_and_format,
                     case.test_stale_version_close_reopen_and_disk_change,
                     case.test_multiple_open_roots_and_implicit_key)

    def test_direct_sources_and_timing(self):
        case = test_server.Client
        self.compare(case, case.test_project_overlay_revert_and_scopes, case.test_packaged_project_and_timing)
