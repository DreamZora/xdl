from pathlib import Path
from answer import monitor

cmd = ["target/engineering/base", Path(__file__).with_name("print_jobs.xum")]
for last, status in [(6, "sampled"), (5, "counterexample")]:
    inputs = [dict(rst=int(i == 0), purge=0, submit=int(i < 3), number=6, busy=int(i == 1),
                   printed=int(i == 3), ticket=last, retry=0) for i in range(4)]
    result = monitor(cmd, inputs)
    assert result["status"] == status and result["accepted"] == 1, result
    if status == "counterexample":
        assert result["first"]["sample"] == 4, result
print("ok")
