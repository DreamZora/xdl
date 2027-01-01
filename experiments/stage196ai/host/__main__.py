"""Host 72 single-packet sessions; never run a compiler or disclose hidden checks here."""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from threading import Thread
from time import monotonic_ns

from ...evidence_output import save_report
from ...stage183ai import host
from . import protocol, transport


def create(path, root):
    raw = path.read_bytes()
    manifest = protocol.packets(raw)
    root.mkdir(parents=True, mode=0o700)
    with (root / "packets.json").open("xb") as f:
        f.write(raw)
    for packet in manifest["packets"]:
        folder = root / packet["id"]
        transport.write_files(folder / "draft", packet["start"])
        shutil.copyfile(Path(host.__file__).with_name("trial.py"), folder / "trial.py")


def results(folder, metadata, batch):
    raw = host.artifact(metadata["run"], "ai196-score", "scores.json")
    received = monotonic_ns()
    scores = json.loads(raw, object_pairs_hook=transport.unique)
    if any(scores[k] != metadata[k] for k in ("run", "prepare", "revision")):
        raise ValueError("unexpected score identity")
    pending = {(item["id"], item["number"]) for item, _ in batch}
    by_id = {}
    for row in scores["results"]:
        pending.remove((row["id"], row["number"]))
        protocol.check_score(row)
        by_id[row["id"]] = row
    if pending:
        raise ValueError("missing verdicts")
    metadata["received_ns"] = received
    save_report(folder / "metadata.json", host.encode(metadata) + "\n")
    with (folder / "scores.json").open("xb") as f:
        f.write(raw)
    return by_id


class Batches(host.Batches):
    """Keep the original envelope, queue and dispatch budget; address only ai196."""

    def process(self, batch, payload):
        meta = dict(self.identity, run=None, ref=self.ref, payload=payload,
                    dispatch_ns=monotonic_ns(), watch_ns=None)
        stage = "dispatch"
        try:
            inputs = dict(validation="ai196", ai_action="grade", ai_payload=payload)
            body = host.encode(dict(ref=self.ref, inputs=inputs)).encode()
            response = host.gh("api", "-X", "POST", "-H", "X-GitHub-Api-Version: 2026-03-10",
                               f"repos/{host.REPO}/actions/workflows/ci.yml/dispatches", "--input", "-", body=body)
            run = meta["run"] = json.loads(response)["workflow_run_id"]
            if type(run) is not int or run < 1:
                raise ValueError("invalid dispatch run ID")
            folder = Path("runs") / str(run)
            folder.mkdir()
            print(f"grading {len(batch)} drafts: run {run}", flush=True)
            stage = "watch"
            try:
                host.gh("run", "watch", str(run), "-R", host.REPO, "--compact", timeout=1920)
            except subprocess.CalledProcessError:
                remote = json.loads(host.fetch("api", f"repos/{host.REPO}/actions/runs/{run}"))
                if remote["status"] != "completed":
                    host.gh("run", "watch", str(run), "-R", host.REPO, "--compact", timeout=1920)
            meta["watch_ns"] = monotonic_ns()
            stage = "identity"
            remote = host.run_info(run, self.ref, self.identity["revision"])
            if remote["workflow_id"] != self.prepare["workflow_id"]:
                raise ValueError("preflight and grading workflows differ")
            meta["remote"] = remote
            stage = "receipt"
            marks = results(folder, meta, batch)
        except Exception as exc:
            # Never redispatch a possibly accepted batch.
            print(f"failed {stage} (run {meta['run']}): {exc}", flush=True)
            for _, future in batch:
                future.set_result((meta, None, stage))
        else:
            for item, future in batch:
                future.set_result((meta, marks[item["id"]], None))


class Session(host.Session):
    def open(self, event):
        p = self.packet
        sections = [self.public["skill"], p["prompt"], "原稿公开检查：" + p["public"]]
        if p["context"]:
            sections.append(p["context"])
        names = ["public", *p["extra"], *self.public["references"]]
        sections.append("用 more 补读：" + "、".join(names))
        sections.append("仅编辑 draft/ 中题目允许的部分，保留其余字节。")
        sections.extend(self.numbered(event, name, text) for name, text in p["start"].items())
        return "\n\n".join(sections)

    def submit(self, event, files):
        self.number += 1
        transport.write_files(self.folder / str(self.number), files)
        event["number"] = self.number
        item = dict(id=self.packet["id"], number=self.number, files=files)
        if host.envelope(self.batches.identity, [(item, None)]) is None:
            event.update(error="payload_size", run=None, result=None, dispatch_ns=None, watched_ns=None)
            self.state["closed"] = True
            return "单稿超出远端传输容量，已收卷。"
        meta, result, error = self.batches.submit(item)
        start = self.state["start_ns"]
        event.update(run=meta["run"], result=result, dispatch_ns=meta["dispatch_ns"] - start,
                     watched_ns=meta["watch_ns"] - start if meta["watch_ns"] else None)
        if error:
            event["error"] = error
            self.state["closed"] = True
            return "评分通道失败，已收卷；本稿不判为电路错误。"
        public = result["public"]
        self.state["closed"] = public["ok"] or self.number == 3 or monotonic_ns() - start > host.BUDGET_NS
        if public["ok"]:
            return "公开通过，已收卷。"
        return ("公开未过，已收卷。" if self.state["closed"] else "公开未过，请修正。") + "\n" + public["error"]

    def handle(self, event, args):
        text = self.respond(event, args)
        event["response"] = text + "\n"
        return text

    def respond(self, event, args):
        action, *rest = args
        event["args"] = rest
        if event["at_ns"] > host.BUDGET_NS:
            self.state["closed"] = True
            event.update(action="error", request=action, error="timeout")
            return "已超时，停止作答。"
        if args == ["open"] and not self.state["events"]:
            return self.open(event)
        if action == "more" and len(rest) == 1:
            name = rest[0]
            if name == "public":
                return self.packet["inputs"]
            if name in self.packet["extra"]:
                return self.numbered(event, name, self.packet["extra"][name])
            if name in self.public["references"]:
                return self.public["references"][name]
        if args == ["submit"] or (action == "more" and len(rest) == 1 and rest[0] in self.packet["start"]):
            try:
                files = transport.read_files(self.draft, self.packet["start"])
            except (OSError, ValueError):
                event.update(action="error", request=action, error="invalid_draft")
                self.state["closed"] = True
                return "草稿文件集合、类型、传输容量或编码不符，已收卷。"
            if action == "more":
                return self.numbered(event, rest[0], files[rest[0]])
            return self.submit(event, files)
        event.update(action="error", request=action, error="invalid_request")
        return "可用 more 文件名 | more public | submit。"


def serve(root, ref):
    os.chdir(root)
    raw = Path("packets.json").read_bytes()
    data = protocol.packets(raw)
    batches = Batches(data, ref)
    if host.artifact(data["prepare"], "ai196-public", "packets.json") != raw:
        raise ValueError("packets differ from the preflight artifact")
    for p in data["packets"]:
        if transport.read_files(Path(p["id"]) / "draft", p["start"]) != p["start"]:
            raise ValueError(f"modified starter: {p['id']}")
    sessions = {p["id"]: Session(p, data, batches) for p in data["packets"]}
    Path("records").mkdir()
    Path("runs").mkdir()
    save_report(Path("prepare.json"), host.encode(batches.prepare) + "\n")
    worker = Thread(target=batches.group)
    server = host.Server("public.sock", host.Request)
    try:
        with server:
            server.sessions = sessions
            worker.start()
            print("ready", len(sessions), flush=True)
            server.serve_forever()
    finally:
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
