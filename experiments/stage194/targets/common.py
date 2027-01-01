"""Helpers for fixed-revision public-source observations only."""

import subprocess


REVISIONS = {
    "xray": "f4pga/prjxray-db/0a0addedd73e7e4139d52a6d8db4258763e0f1f3",
    "mistral": "Ravenslofty/mistral/665cb3c249458018d34f9edac6fdccd43fe797c4",
    "old_mistral": "Ravenslofty/mistral/e8616717ba758d7515a77fdeb8d7ef53f3ac5471",
    "litex": "litex-hub/litex-boards/a32bc4da10e4eaf23ca2434d95d466533dfa0131",
}


class Difference(ValueError):
    def __init__(self, field, actual, expected):
        self.detail = dict(field=field, actual=actual, expected=expected)
        super().__init__(f"{field}: got {actual!r}, expected {expected!r}")


def check(field, actual, expected):
    if actual != expected:
        raise Difference(field, actual, expected)


class Audit:
    def __init__(self):
        self.inputs = []
        self.rejections = []

    def data(self, source, path):
        url = f"https://raw.githubusercontent.com/{REVISIONS[source]}/{path}"
        self.inputs.append(url)
        return subprocess.check_output([
            "curl", "-q", "-fsSL", "--proto", "=https", "--max-time", "90", "--retry", "2", url,
        ])

    def read(self, source, path):
        return self.data(source, path).decode("utf-8")

    def reject(self, field, actual, function, *args):
        try:
            function(*args)
        except Difference as err:
            check("first difference", err.detail["field"], field)
            check(field + " counterexample", err.detail["actual"], actual)
            self.rejections.append(err.detail)
        else:
            raise ValueError(f"{field}: counterexample accepted")
