"""Shared release manifest checks and the private 1.0.x materials inventory."""
from pathlib import Path
from urllib.request import urlopen

from ..stage72 import digest, encode, require
from ..stage84bom import output

# The last XDL tree fixes both the historical package-name boundary and the
# pre-rename build tools embedded in private 1.0.x materials.
LAST_XDL = "7eaade1561958400400f575d9ec6ba538c078b1ab2cece05d7929679ddc88bf1"
SUMMARY = "verification.json"
INDEX = "SHA256SUMS"
VERSIONS = ("1.0.0", "1.0.1")


def sums(report):
    items = {**report["archives"], SUMMARY: digest(encode(report))}
    return "".join(f"{sha}  {name}\n" for name, sha in sorted(items.items())).encode()


def package_name(version):
    require(version in VERSIONS, "unsupported materials version")
    return f"xdl-{version}-linux-x86_64-materials.tar.gz"


PACKAGE = package_name("1.0.0")
BASE = "https://archive.ubuntu.com/ubuntu/pool/main/g/glibc/"
LIBC = "2.43-2ubuntu2.9"
SOURCES = {
    "glibc_2.43-2ubuntu2.9.dsc": "8aba6e16af8ccfdf52bbbbe6304f1a31020e9d3587933a4935ffe88c884723f5",
    "glibc_2.43.orig.tar.xz": "d9c86c6b5dbddb43a3e08270c5844fc5177d19442cf5b8df4be7c07cd5fa3831",
    "glibc_2.43.orig.tar.xz.asc": "0a725eb20ceb526abf52d3129f03e0399afa0d97ffa1dd779bed42958ab23326",
    "glibc_2.43-2ubuntu2.9.debian.tar.xz": "527606cbb3554357616563798dd2c5ee90c63a88c443b2a8e159bd88befe0963",
}


def glibc_files(cache):
    files = {}
    for name, expected in SOURCES.items():
        if cache:
            raw = (cache / name).read_bytes()
        else:
            with urlopen(BASE + name, timeout=100) as response:
                raw = response.read()
        require(digest(raw) == expected, "glibc source mismatch: " + name)
        files["glibc/" + name] = raw
    return files


def safe(files):
    forbidden = (bytes(Path.home()), bytes(Path.cwd()), b"/home/", b"/root/.cargo/")
    for name, data in files.items():
        require(name and Path(name).as_posix() == name and not Path(name).is_absolute()
                and ".." not in Path(name).parts and data, name)
        require(not any(p in data for p in forbidden), "local path in " + name)


def sysroot():
    return Path(output("rustc", "--print", "sysroot"))
