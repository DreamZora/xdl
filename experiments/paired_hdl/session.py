"""Public request channel and asynchronous, one-way hidden scoring."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import socket
from socketserver import ThreadingUnixStreamServer, StreamRequestHandler
from threading import Lock, Semaphore
from time import monotonic_ns, time_ns

from .contracts import changes
from .hardware import FILES, evaluate, read_file, Rejected
from .report import BUDGET_NS, report


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def check(paths, folder, job, edits, source, cases):
    if not edits["scope"]:
        return dict(ok=False, compiled=False, error="只能改标记内的内容，不能改标记本身", tools=[])
    return evaluate(paths, job["lang"], source, folder, cases)


def feedback(result):
    if "error" in result:
        return result["error"]
    item, = result["cases"]
    return item.get("error", "PASS") + " " + encode(item.get("cost", {}))


def score(paths, folder, job, edits, source, cases, dst, start, received):
    begin = monotonic_ns() - start
    result = check(paths, folder, job, edits, source, cases)
    result.update(received_ns=received, begin_ns=begin, end_ns=monotonic_ns() - start)
    with dst.open("x") as file:
        file.write(encode(result))


class Session:
    def __init__(self, host, job):
        self.host = host
        self.lock = Lock()
        self.job = job
        self.folder = Path("sealed") / job["task"]
        self.source = FILES[job["lang"]]
        self.draft = Path(job["id"]) / "draft" / self.source
        self.origin = (self.folder / "start" / self.source).read_bytes()
        self.data = host.settings["tasks"][job["task"]]
        self.root = Path("records") / job["id"]
        self.state = dict(events=[], closed=False)
        self.seen = set()
        self.drafts = 0

    def numbered(self, event, source):
        lines = []
        for n, line in enumerate(source.decode().splitlines(), 1):
            text = f"{n}: {line}\n"
            size = len(text.encode())
            event["source"] += size
            if text in self.seen:
                event["repeated"] += size
            self.seen.add(text)
            lines.append(text)
        return "".join(lines)

    def opening(self, event):
        self.root.mkdir()
        baseline = self.data["preflight"]["start"][self.job["lang"]]
        first = feedback({"cases": baseline["cases"][:1]})
        return "\n".join((
            (self.folder / "task.md").read_text(),
            f"只可编辑 draft/{self.source} 各 // BEGIN 与 // END 之间的内容。保留标记和其他行。",
            "公开配置：" + encode(self.data["cases"][0]),
            "原稿：" + first, self.numbered(event, self.origin),
            "补读：python3 -B trial.py more source 或 more public.sv。",
            "交稿：python3 -B trial.py submit。公开通过即收卷；否则可修正两次，总限时 15 分钟。",
        ))

    def submit(self, event):
        if set(self.draft.parent.iterdir()) != {self.draft}:
            raise ValueError("请只保留指定的源码文件")
        source = read_file(self.draft)
        if len(source) > 65536:
            raise ValueError("草稿超过 64 KiB")
        self.drafts += 1
        save = self.root / str(self.drafts)
        save.mkdir()
        (save / self.source).write_bytes(source)
        edits = changes(self.origin, source)
        args = (self.host.settings["paths"], self.folder, self.job, edits, source)
        with self.host.slots:
            event["begin_ns"] = monotonic_ns() - self.state["start_ns"]
            result = check(*args, self.data["cases"][:1])
        ok = result["ok"]
        event.update(edits, number=self.drafts, passed=ok, compiled=result["compiled"],
                     tools=result.pop("tools"), public=result)
        self.state["closed"] = ok or self.drafts == 3
        header = "通过，停止作答" if ok else "未通过，已收卷" if self.state["closed"] else "未通过，请修正"
        return (header + "\n" + feedback(result),
                (*args, self.data["cases"][1:], save / "independent.json"))

    def dispatch(self, args):
        with self.lock:
            if not args:
                raise ValueError("open | more source | more public.sv | submit")
            if args == ["open"] and "start_ns" not in self.state:
                self.state.update(start_ns=monotonic_ns(), utc_ns=time_ns())
            if "start_ns" not in self.state:
                raise ValueError("请先 open")
            start = self.state["start_ns"]
            elapsed = monotonic_ns() - start
            if self.state["closed"] or elapsed > BUDGET_NS:
                return "本会话已结束\n"
            event = dict(action=args[0], at_ns=elapsed, source=0, repeated=0, tools=[])
            pending = None
            if args == ["open"] and not self.state["events"]:
                message = self.opening(event)
            elif args == ["more", "source"]:
                message = self.numbered(event, read_file(self.draft))
            elif args == ["more", "public.sv"]:
                message = (self.folder / "public.sv").read_text()
            elif args == ["submit"]:
                message, pending = self.submit(event)
            else:
                raise ValueError("仅可 open 一次；more source | more public.sv | submit")
            event.update(visible=len(message.encode()) + 1, end_ns=monotonic_ns() - start)
            self.state["events"].append(event)
            (self.root / "events.json").write_text(encode(self.state))
            if pending:
                self.host.scores.append(self.host.pool.submit(
                    score, *pending, start, monotonic_ns() - start))
            return message + "\n"


class Request(StreamRequestHandler):
    def handle(self):
        payload = self.rfile.readline(1024)
        if payload == b"finish\n":
            self.server.shutdown()
            return
        try:
            key, *args = json.loads(payload)
            reply = self.server.sessions[key].dispatch(args)
        except (KeyError, ValueError, OSError, Rejected) as exc:
            reply = str(exc) + "\n"
        self.wfile.write(reply.encode())


def serve(root, workers):
    os.chdir(root)
    settings = json.loads(Path("manifest.json").read_text())
    Path("records").mkdir()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        with ThreadingUnixStreamServer("public.sock", Request) as server:
            server.settings = settings
            server.slots = Semaphore(workers)
            server.pool = pool
            server.scores = []
            server.sessions = {job["id"]: Session(server, job) for job in settings["jobs"]}
            print("ready", len(server.sessions), flush=True)
            server.serve_forever()
        Path("public.sock").unlink()
        for future in server.scores:
            future.result()
    Path("complete").touch(exist_ok=False)


def finish(root):
    os.chdir(root)
    with socket.socket(socket.AF_UNIX) as client:
        client.connect("public.sock")
        client.sendall(b"finish\n")


def collect(root, out):
    if not (root / "complete").exists():
        raise ValueError("wait for the judge to finish")
    manifest = json.loads((root / "manifest.json").read_text())
    out.mkdir(parents=True)
    receipts = []
    for job in manifest["jobs"]:
        sub = root / "records" / job["id"]
        state = json.loads((sub / "events.json").read_text()) if sub.exists() else dict(events=[])
        state.pop("start_ns", None)
        for event in state["events"]:
            if event["action"] != "submit":
                continue
            saved = sub / str(event["number"])
            event["independent"] = json.loads((saved / "independent.json").read_text())
            copy = out / job["id"] / saved.name
            copy.mkdir(parents=True)
            file = FILES[job["lang"]]
            shutil.copyfile(saved / file, copy / file)
        receipts.append(encode(dict(job, **state)))
    (out / "attempts.jsonl").write_text("".join(row + "\n" for row in receipts))
    (out / "preflight.json").write_text(encode(dict(practice=manifest["practice"],
                                                    tasks=manifest["tasks"])) + "\n")
    return report(out)
