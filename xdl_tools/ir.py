"""Formats accepted by tools that preserve the compiler's typed bit patterns."""

# V2 adds sint words. A V2 project can still contain unsigned V1 definitions.
MODULE_FORMATS = ("xdl-ir-v1", "xdl-ir-v2")
PROJECT_FORMATS = ("xdl-project-v1", "xdl-project-v2")
SIGNATURE_FORMATS = ("xdl-signature-v1", "xdl-signature-v2")
