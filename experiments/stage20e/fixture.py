"""A loopback-only smart HTTP service for a temporary repository and ephemeral certificate."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import ssl
import subprocess
from threading import Thread
from urllib.parse import urlsplit


def git(repo, *args):
    env = dict(PATH=os.defpath, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_DATE="2025-01-01T00:00:00Z", GIT_COMMITTER_DATE="2025-01-01T00:00:00Z")
    return subprocess.check_output(["git", "-c", "user.name=Xumi Test", "-c", "user.email=xumi@example.invalid",
                                    "-c", f"core.hooksPath={os.devnull}", *args],
                                   cwd=repo, env=env, text=True).strip()


def repository(repo, algorithm):
    repo.mkdir()
    git(repo, "init", "-q", "--template=", f"--object-format={algorithm}")
    (repo / "math.xum").write_text('library Math { export Op from "impl/Op.xum" }\n')
    (repo / "impl").mkdir()
    impl = repo / "impl/Op.xum"
    impl.write_text("module Op(in x: bit, out q: bit) { drive q = !x }\n")
    (repo / "untouched").write_text("not Xumi")
    (repo / "Link.xum").symlink_to("math.xum")
    (repo / "Executable.xum").write_text("text")
    (repo / "Executable.xum").chmod(0o755)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "inverse")
    first = git(repo, "rev-parse", "HEAD")
    impl.write_text("module Op(in x: bit, out q: bit) { drive q = x }\n")
    git(repo, "commit", "-qam", "identity")
    second = git(repo, "rev-parse", "HEAD")
    impl.write_text("uncommitted broken worktree\n")
    return first, second


@contextmanager
def tls_origin(root, repo, *, on_request=None):
    cert, key = root / "cert.pem", root / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", key, "-out", cert], stderr=subprocess.PIPE, check=True,
                   env={"PATH": os.defpath})
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    requests = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def handle(self):
            try:
                super().handle()
            except ConnectionResetError:
                # The untrusted-certificate probe closes before sending an HTTP request.
                if getattr(self, "raw_requestline", None):
                    raise

        def do_GET(self):
            url = urlsplit(self.path)
            requests.append(self.command)
            if on_request:
                on_request()
            if url.path not in ("/repo/info/refs", "/repo/git-upload-pack"):
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            env = dict(PATH=os.defpath, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                       GIT_PROJECT_ROOT=str(root), GIT_HTTP_EXPORT_ALL="1", PATH_INFO=url.path,
                       QUERY_STRING=url.query, REQUEST_METHOD=self.command, CONTENT_LENGTH=str(length),
                       CONTENT_TYPE=self.headers.get("Content-Type", ""),
                       HTTP_GIT_PROTOCOL=self.headers.get("Git-Protocol", ""))
            response = subprocess.check_output(["git", "http-backend"], input=self.rfile.read(length),
                                               env=env, cwd=root, timeout=10)
            head, body = response.split(b"\r\n\r\n", 1)
            self.send_response(200)
            for line in head.splitlines():
                name, value = line.decode().split(": ", 1)
                self.send_header(name, value)
            self.send_header("Connection", "close")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET

        def log_message(self, *args):
            pass

    assert repo == root / "repo"
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"https://127.0.0.1:{server.server_port}/repo", cert, requests
        finally:
            server.shutdown()
            thread.join()
