"""Fixed physical-core comparisons under observed host contention."""
from pathlib import Path
from ..stage74.report import require

HERE = Path(__file__).resolve().parent
CORES = [[10, 26], [12, 28]]
CPUS = [10, 12, 26, 28]


def partition_snapshot(pid=None):
    membership = Path("/proc/self/cgroup").read_text()
    if pid is not None:
        require(Path(f"/proc/{pid}/cgroup").read_text() == membership,
                "child left benchmark partition")
    path = Path("/sys/fs/cgroup")/membership.strip().split("::/")[1]
    files = ["cpuset.cpus.partition", "cpuset.cpus.effective", "cpuset.cpus.exclusive.effective"]
    values = [(path/f).read_text().strip() for f in files]
    require(values == ["isolated", "10,12,26,28", "10,12,26,28"], "inactive or changed partition")
    return values
