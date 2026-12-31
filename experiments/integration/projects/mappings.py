"""Hold one V1 process still and vary only the file identity of a second copy."""
import argparse
from collections import Counter
from itertools import islice
import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..build import binary, identity
from ...stage72 import encode
from ...stage87counter.__main__ import child
from ...stage87long import hashes, packet, schedule
from ...stage87long.isolated import inode
from ...stage87long.run import memory, save, send
from ...stage87startup.__main__ import ready
from . import read, receipt_for

ARCHIVE = Path(__file__).with_name("mappings.json")
FINAL = ARCHIVE.parent / "production" / ARCHIVE.name
PHASES = ("alone", "same", "after_same", "copy", "after_copy")
FIELDS = ("Rss", "Pss", "Anonymous", "Shared_Clean", "Shared_Dirty", "Private_Clean", "Private_Dirty")


def prepare(proc, folder):
    stream = []
    for i, step in islice(schedule(), 25):  # startup and one full round ending in repaired
        req, files, hot, cold = packet(i, step)
        save(folder, files)
        stream.append(hashes(req, files, send(proc, req, hot, step.name), cold)[:3])
    ready(proc)
    return stream


def sample(proc):
    ready(proc)
    root = Path(f"/proc/{proc.pid}")
    exe = inode(root / "exe")
    # On this Btrfs subvolume smaps and stat use different device numbers.
    path = os.readlink(root / "exe")
    groups = {}
    for line in (root / "smaps").read_text().splitlines():
        fields = line.split(None, 5)
        if "-" in fields[0]:
            _, flags, _, _, _, *name = fields
            if name == [path]:
                group = "elf_rw" if "w" in flags else "elf_ro"
            else:
                group = "heap" if name == ["[heap]"] else "other"
            totals = groups.setdefault(group, Counter())
        elif fields[0][:-1] in FIELDS:
            totals[fields[0][:-1]] += int(fields[1])
    return dict(exe=exe, groups=groups, memory=memory(proc.pid, details=True))


def collect(root, *, production=False):
    compiler = identity(root, production=production)["programs"]["B"]
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        first, control = work / "xumi", work / "other"
        for path in (first, control):
            copyfile(binary(root, "B"), path)
            path.chmod(0o500)
            require(digest(path) == compiler, "wrong copy")
        peers, rows = {}, {}
        with child(work, first, 1) as proc:
            stream = prepare(proc, work)
            rows["alone"] = sample(proc)
            for label, path in (("same", first), ("copy", control)):
                folder = work / label
                folder.mkdir()
                with child(folder, path, 1) as peer:
                    require(prepare(peer, folder) == stream, "different project")
                    peers[label] = inode(Path(f"/proc/{peer.pid}/exe"))
                    rows[label] = sample(proc)
                rows["after_" + label] = sample(proc)
        require(digest(first) == digest(control) == compiler, "program changed")
    return dict(compiler=compiler, stream=stream, peers=peers, rows=rows)


def review(data, *, production=False):
    rows = data["rows"]
    first = rows["alone"]
    require(data["compiler"] == receipt_for(production)["programs"]["B"]
            and data["stream"] == [hashes(*packet(i, step))[:3] for i, step in islice(schedule(), 25)],
            "program or replies")
    require(set(rows) == set(PHASES) and data["peers"]["same"] == first["exe"]
            != data["peers"]["copy"], "wrong inode control")
    summary = {}
    for label in PHASES:
        row = rows[label]
        m, groups = row["memory"], row["groups"]
        require(row["exe"] == first["exe"] and all(m[k] == first["memory"][k]
                for k in ("pid", "start", "fds", "rss")), "session changed")
        require(set(groups) == {"elf_ro", "elf_rw", "heap", "other"}, "incomplete mapping groups")
        all_pages = Counter()
        for pages in groups.values():
            require(set(pages) == set(FIELDS) and pages["Rss"] == sum(pages[k] for k in FIELDS[3:]),
                    "missing pages")
            all_pages.update(pages)
        require(all_pages["Rss"] == m["rss"] and all_pages["Private_Dirty"] == m["dirty"]
                and all_pages["Private_Clean"] == m["clean"] and m["clean"]+m["dirty"] == m["private"],
                "smaps and rollup disagree")
        ro = groups["elf_ro"]
        summary[label] = dict(private=m["private"], pss=m["pss"], rss=m["rss"],
                              elf_private=ro["Private_Clean"]+ro["Private_Dirty"],
                              elf_shared=ro["Shared_Clean"]+ro["Shared_Dirty"],
                              anonymous=all_pages["Anonymous"], heap=groups["heap"]["Rss"])
    alone, shared = summary["alone"], summary["same"]
    delta = alone["private"] - shared["private"]
    require(delta > 0 and shared["pss"] < alone["pss"] and
            shared == dict(alone, private=alone["private"]-delta, pss=shared["pss"],
                           elf_private=alone["elf_private"]-delta, elf_shared=alone["elf_shared"]+delta),
            "drop not explained by shared ELF")
    require(all(row == alone for label, row in summary.items() if label != "same"), "control changed")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--production", action="store_true")
    args = parser.parse_args()
    args.out = args.out or (FINAL if args.production else ARCHIVE)
    if args.work:
        require(not args.out.exists(), "choose a new file")
        report = collect(args.work.resolve(), production=args.production)
        with args.out.open("xb") as out:
            out.write(encode(report))
    print(json.dumps(review(read(args.out), production=args.production), indent=2))
