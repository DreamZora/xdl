"""Serve one sealed packet per participant and batch drafts for GitHub Actions."""
import argparse
import base64
from concurrent.futures import Future, ThreadPoolExecutor
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import socket
from socketserver import StreamRequestHandler, ThreadingUnixStreamServer
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import monotonic_ns, sleep, time_ns
import zlib

from ..evidence_output import save_report
from .report import BUDGET_NS, check_assignments
from .transport import unique


REPO = "DreamZora/xumi"
LIMIT = 32 * 1024
BATCH_NS = 5_000_000_000


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def packets(raw):
    data = json.loads(raw, object_pairs_hook=unique)
    if (not re.fullmatch("[0-9a-f]{64}", data["revision"])
            or type(data["prepare"]) is not int or data["prepare"] <= 0):
        raise ValueError("invalid preparation identity")
    check_assignments(data["packets"])
    return data


def create(path, root):
    raw = path.read_bytes()
    data = packets(raw)
    root.mkdir(parents=True, mode=0o700)
    with (root / "packets.json").open("xb") as f:
        f.write(raw)
    for packet in data["packets"]:
        folder = root / packet["id"]
        draft = folder / "draft"
        draft.mkdir(parents=True)
        shutil.copyfile(Path(__file__).with_name("trial.py"), folder / "trial.py")
        for name, text in packet["start"].items():
            with (draft / name).open("xb") as f:
                f.write(text.encode())


def gh(*args, body=None, timeout=60):
    # Pass drafts by stdin, never interpolate them in an argument or command.
    proc = subprocess.run(["gh", *args], input=body, capture_output=True, timeout=timeout, check=True)
    return proc.stdout


def fetch(*args):
    """Retry transient read failures, never a dispatch or a failed evaluation."""
    for delay in (1, 3, 8):
        try:
            return gh(*args)
        except subprocess.CalledProcessError as ex:
            if not re.search(rb"HTTP (404|5[0-9]{2})|timed out|connection reset", ex.stderr):
                raise
            sleep(delay)
    return gh(*args)


def run_info(run, ref, revision):
    data = json.loads(fetch("api", f"repos/{REPO}/actions/runs/{run}"))
    if (data["id"] != run or data["event"] != "workflow_dispatch" or data["head_branch"] != ref
            or data["head_sha"] != revision or data["head_repository"]["full_name"] != REPO
            or data["path"] != ".github/workflows/ci.yml" or data["conclusion"] != "success"):
        raise ValueError(f"wrong or unsuccessful run {run} for {ref}@{revision}")
    return {key: data[key] for key in ("id", "workflow_id", "event", "path", "head_branch", "head_sha",
                                       "conclusion", "created_at", "run_started_at", "updated_at")}


def envelope(identity, batch):
    raw = encode(dict(identity, submissions=[item for item, _ in batch])).encode()
    zipped = base64.b64encode(zlib.compress(raw)).decode("ascii")
    if len(raw) <= 1_048_576 and len(zipped) <= 60_000:
        return zipped
    return None


def artifact(run, name, filename):
    with TemporaryDirectory() as dest:
        fetch("run", "download", str(run), "-R", REPO, "-n", name, "-D", dest)
        return (Path(dest) / filename).read_bytes()


def results(folder, metadata, batch):
    run = metadata["run"]
    raw = artifact(run, "ai183-score", "scores.json")
    received = monotonic_ns()
    scores = json.loads(raw, object_pairs_hook=unique)
    if any(scores[key] != metadata[key] for key in ("run", "prepare", "revision")):
        raise ValueError("unexpected score identity")
    pending = {(item["id"], item["number"]) for item, _ in batch}
    by_id = {}
    for row in scores["results"]:
        pending.remove((row["id"], row["number"]))
        if (type(row["public"]["ok"]) is not bool or type(row["independent"]["ok"]) is not bool
                or not isinstance(row["public"]["error"], str)):
            raise ValueError("malformed verdict")
        by_id[row["id"]] = row
    if pending:
        raise ValueError("missing verdicts")
    metadata["received_ns"] = received
    save_report(folder / "metadata.json", encode(metadata) + "\n")
    with (folder / "scores.json").open("xb") as f:
        f.write(raw)
    return by_id


class Batches:
    def __init__(self, manifest, ref):
        self.identity = {k: manifest[k] for k in ("prepare", "revision")}
        self.ref = ref
        self.prepare = run_info(manifest["prepare"], ref, manifest["revision"])
        self.queue = Queue()

    def process(self, batch, payload):
        meta = dict(self.identity, run=None, ref=self.ref, payload=payload,
                    dispatch_ns=monotonic_ns(), watch_ns=None)
        stage = "dispatch"
        try:
            inputs = {"ai_action": "grade", "ai_payload": payload}
            body = encode({"ref": self.ref, "inputs": inputs}).encode()
            response = gh("api", "-X", "POST", "-H", "X-GitHub-Api-Version: 2026-03-10",
                          f"repos/{REPO}/actions/workflows/ci.yml/dispatches", "--input", "-", body=body)
            run = meta["run"] = json.loads(response)["workflow_run_id"]
            if type(run) is not int or run < 1:
                raise ValueError("invalid dispatch run ID")
            folder = Path("runs") / str(run)
            folder.mkdir()
            print(f"grading {len(batch)} drafts: run {run}", flush=True)
            stage = "watch"
            try:
                gh("run", "watch", str(run), "-R", REPO, "--compact", timeout=1920)
            except subprocess.CalledProcessError:
                # Watch may see a newly issued ID before it is available.
                remote = json.loads(fetch("api", f"repos/{REPO}/actions/runs/{run}"))
                if remote["status"] != "completed":
                    gh("run", "watch", str(run), "-R", REPO, "--compact", timeout=1920)
            meta["watch_ns"] = monotonic_ns()
            stage = "identity"
            remote = run_info(run, self.ref, self.identity["revision"])
            if remote["workflow_id"] != self.prepare["workflow_id"]:
                raise ValueError("preflight and grading workflows differ")
            meta["remote"] = remote
            stage = "receipt"
            marks = results(folder, meta, batch)
        except Exception as exc:
            # A lost response may still mean GitHub accepted a dispatch. Never
            # issue another run automatically or count transport loss as a miss.
            for _, future in batch:
                future.set_result((meta, None, stage))
            print(f"failed {stage} (run {meta['run']}): {exc}", flush=True)
        else:
            for item, future in batch:
                future.set_result((meta, marks[item["id"]], None))

    def group(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            while (first := self.queue.get()) is not None:
                batch = [first]
                deadline = monotonic_ns() + BATCH_NS
                while len(batch) < 16:
                    left = deadline - monotonic_ns()
                    if left <= 0:
                        break
                    try:
                        item = self.queue.get(timeout=left / 1e9)
                    except Empty:
                        break
                    # The sentinel is sent only after all client threads exit.
                    if not envelope(self.identity, [*batch, item]):
                        pool.submit(self.process, batch, envelope(self.identity, batch))
                        batch = []
                    batch.append(item)
                pool.submit(self.process, batch, envelope(self.identity, batch))

    def submit(self, draft):
        pending = Future()
        self.queue.put((draft, pending))
        return pending.result()


def read_draft(folder, names):
    if folder.is_symlink() or {p.name for p in folder.iterdir()} != set(names):
        raise ValueError("invalid draft tree")
    files = {}
    remaining = LIMIT
    for name in names:
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("expected a single regular source file")
        with path.open("rb") as f:
            raw = f.read(remaining + 1)
        remaining -= len(raw)
        if remaining < 0 or b"\0" in raw:
            raise ValueError("invalid source size or encoding")
        files[name] = raw.decode()
    return files


class Session:
    def __init__(self, packet, public, batches):
        self.packet = packet
        self.public = public
        self.batches = batches
        self.folder = Path("records") / packet["id"]
        self.draft = Path(packet["id"]) / "draft"
        self.state = dict(batches.identity, closed=False, events=[])
        self.seen = set()
        self.number = 0
        self.lock = Lock()

    def numbered(self, event, name, source):
        lines = [f"--- {name} ---"]
        for n, text in enumerate(source.splitlines(), 1):
            line = f"{n}: {text}"
            key = name, n, text
            size = len(line.encode()) + 1
            event["source"] += size
            if key in self.seen:
                event["repeated"] += size
            self.seen.add(key)
            lines.append(line)
        return "\n".join(lines)

    def open(self, event):
        p = self.packet
        sections = [self.public["skill"], p["prompt"], "原稿公开检查：" + p["public"]]
        if p["context"]:
            sections.append(p["context"])
        names = list(p["extra"]) + list(self.public["references"])
        sections.append("可补读的固定资料：" + "、".join(names))
        sections.append("仅可编辑 draft/ 下的标记区，保留边界及区外字节。全稿最多 32 KiB UTF-8。")
        sections += [self.numbered(event, name, text) for name, text in p["start"].items()]
        sections.append("补读：more 文件名 或 more public.jsonl；用法：explain 主题；整稿提交：submit。")
        return "\n\n".join(sections)

    def submit(self, event, files):
        self.number += 1
        snapshot = self.folder / str(self.number)
        snapshot.mkdir()
        for name, text in files.items():
            with (snapshot / name).open("xb") as f:
                f.write(text.encode())
        event["number"] = self.number
        item = {"id": self.packet["id"], "number": self.number, "files": files}
        meta, result, error = self.batches.submit(item)
        start = self.state["start_ns"]
        event.update(run=meta["run"], result=result, dispatch_ns=meta["dispatch_ns"] - start,
                     watched_ns=meta["watch_ns"] - start if meta["watch_ns"] else None)
        if error:
            event["error"] = error
            self.state["closed"] = True
            return "评分通道失败，已收卷；本稿不判为电路错误。"
        public = result["public"]
        self.state["closed"] = public["ok"] or self.number == 3 or monotonic_ns() - start > BUDGET_NS
        if public["ok"]:
            return "公开通过，已收卷。"
        return ("公开未过，已收卷。" if self.state["closed"] else "公开未过，请修正。") + "\n" + public["error"]

    def handle(self, event, args):
        action, *rest = args
        event["args"] = rest
        if event["at_ns"] > BUDGET_NS:
            self.state["closed"] = True
            event.update(action="error", request=action, error="timeout")
            return "已超时，停止作答。"
        if args == ["open"] and not self.state["events"]:
            return self.open(event)
        if action == "explain" and len(rest) == 1:
            return self.public["explain"].get(rest[0], "无该主题；用 explain --help 查看可选主题。")
        if action == "more" and len(rest) == 1:
            name = rest[0]
            if name == "public.jsonl":
                return self.packet["inputs"]
            if name in self.packet["extra"]:
                return self.numbered(event, name, self.packet["extra"][name])
            if name in self.public["references"]:
                text = self.public["references"][name]
                return self.numbered(event, name, text) if name.endswith(".xum") else text
        if args == ["submit"] or (action == "more" and len(rest) == 1 and rest[0] in self.packet["start"]):
            try:
                files = read_draft(self.draft, self.packet["start"])
            except (OSError, ValueError):
                event.update(action="error", request=action, error="invalid_draft")
                self.state["closed"] = True
                return "草稿文件集合、大小、类型或编码不符，已收卷。"
            if action == "more":
                return self.numbered(event, rest[0], files[rest[0]])
            return self.submit(event, files)
        event.update(action="error", request=action, error="invalid_request")
        return "可用 more 文件名 | explain 主题 | submit。"

    def dispatch(self, args):
        with self.lock:
            if self.state["closed"]:
                return "会话已结束。\n"
            if not self.state["events"]:
                if args != ["open"]:
                    return "请先 open。\n"
                self.state.update(start_ns=monotonic_ns(), utc_ns=time_ns())
                self.folder.mkdir()
            start = self.state["start_ns"]
            event = dict(action=args[0], at_ns=monotonic_ns() - start, source=0, repeated=0)
            message = self.handle(event, args) + "\n"
            event.update(visible=len(message.encode()), end_ns=monotonic_ns() - start)
            if event["end_ns"] > BUDGET_NS:
                self.state["closed"] = True
            self.state["events"].append(event)
            # Journal each operation; write the terminal snapshot only once.
            with (self.folder / "events.jsonl").open("a", encoding="utf-8") as log:
                print(encode(event), file=log)
            if self.state["closed"]:
                self.save()
            return message

    def save(self):
        save_report(self.folder / "events.json", encode(self.state) + "\n")

    def finish(self):
        if not self.state["events"] or self.state["closed"]:
            return
        elapsed = monotonic_ns() - self.state["start_ns"]
        if elapsed > BUDGET_NS:
            self.state["events"].append(dict(action="error", request="finish", error="timeout",
                                             at_ns=elapsed, end_ns=elapsed, source=0, repeated=0, visible=0))
        self.state["closed"] = True
        self.save()


class Request(StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline(2048)
        if line == b"finish\n":
            self.server.shutdown()
            return
        try:
            query = json.loads(line)
            if not isinstance(query, list) or len(query) < 2 or not all(isinstance(s, str) for s in query):
                raise ValueError("invalid query")
            key, *args = query
            session = self.server.sessions[key]
        except (KeyError, ValueError):
            self.wfile.write(b"invalid request\n")
            return
        reply = session.dispatch(args)
        try:
            self.wfile.write(reply.encode())
        except BrokenPipeError:
            print(f"{key}: participant disconnected; reply recorded", flush=True)


class Server(ThreadingUnixStreamServer):
    request_queue_size = 72
    failed = False

    def handle_error(self, request, client_address):
        self.failed = True
        super().handle_error(request, client_address)


def serve(root, ref):
    # Relative socket paths also work for long temporary directory names.
    os.chdir(root)
    raw = Path("packets.json").read_bytes()
    data = packets(raw)
    batches = Batches(data, ref)
    if artifact(data["prepare"], "ai183-public", "packets.json") != raw:
        raise ValueError("packets differ from the preflight artifact")
    for packet in data["packets"]:
        folder = Path(packet["id"])
        if read_draft(folder / "draft", packet["start"]) != packet["start"]:
            raise ValueError(f"modified initial draft: {folder}")
    sessions = {p["id"]: Session(p, data, batches) for p in data["packets"]}
    Path("records").mkdir()
    Path("runs").mkdir()
    save_report(Path("prepare.json"), encode(batches.prepare) + "\n")
    worker = Thread(target=batches.group)
    server = Server("public.sock", Request)
    try:
        with server:
            server.sessions = sessions
            worker.start()
            print("ready", len(sessions), flush=True)
            server.serve_forever()
    finally:
        # server_close joins request threads. No client can submit after this point.
        batches.queue.put(None)
        worker.join()
        Path("public.sock").unlink()
    if server.failed:
        raise RuntimeError("host request failed; do not score a partial archive")
    for session in sessions.values():
        session.finish()
    Path("complete").touch(exist_ok=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    ops = parser.add_subparsers(dest="command", required=True)
    prepare = ops.add_parser("create")
    prepare.add_argument("packets", type=Path)
    prepare.add_argument("root", type=Path)
    start = ops.add_parser("serve")
    start.add_argument("root", type=Path)
    start.add_argument("--ref", required=True)
    ops.add_parser("finish").add_argument("root", type=Path)
    args = parser.parse_args()
    if args.command == "create":
        create(args.packets, args.root)
    elif args.command == "serve":
        serve(args.root, args.ref)
    else:
        os.chdir(args.root)
        with socket.socket(socket.AF_UNIX) as client:
            client.connect("public.sock")
            client.sendall(b"finish\n")


if __name__ == "__main__":
    main()
