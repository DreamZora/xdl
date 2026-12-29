"""88f guard checks for SavedMap and the generated row format."""
from pathlib import Path

from ..stage88verify import PROGRAMS as BASE, SOURCES as PRIOR

HERE = Path(__file__).resolve().parent
PATCH = HERE / "guard.patch"
PROGRAMS = dict(A=BASE["B"], B="ef73b519511c83d04e17f80367918fababcd5a21fc37c4e7dd9f1ad39f595e3f")
SOURCES = dict(A=PRIOR["B"], B="79a0c92f1652f149f8f497dfd70f27b718259c91dddae8f7a6dfbe66196a5cd7")
