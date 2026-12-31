"""Frozen paired tasks and independent per-bit oracle for the fourth round."""
from pathlib import Path

from ..stage78lang import word
from ..stage80select import Case, addresses, ternary

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[0])


class Edit(Case):
    @property
    def inputs(self):
        return dict(super().inputs, tag=3)

    @property
    def outputs(self):
        return dict(super().outputs, echo=3)

    def expect(self, bits):
        return super().expect(bits[:-3]) + bits[-3:]

    def inputs_text(self):
        # Rotate the unrelated bypass value and include one partially unknown tag.
        k = self.n*self.w
        payloads = [""]
        if self.w:
            tagged = "".join(word(11*i + 3, self.w) for i in reversed(range(self.n)))
            payloads = ["0"*k, "1"*k, tagged]
            for i in range(k):
                payloads.extend([word(1 << i, k), tagged[:i]+"x"+tagged[i+1:]])
        for data in payloads:
            for i, index in enumerate(ternary(addresses(self.n))):
                yield data+index+word(i, 3)
                yield data+index+"x01"


ORDER = (("Select", "explicit"), ("Select", "library"),
         ("Decode", "library"), ("Decode", "explicit"))
STAGES = dict(start=(Edit(3, 5), Edit(5)), first=(Edit(5, 5), Edit(9)))
