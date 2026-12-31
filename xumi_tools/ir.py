"""Formats accepted by tools that preserve the compiler's typed bit patterns."""

# V2 adds sint words. A V2 project can still contain unsigned V1 definitions.
MODULE_FORMATS = ("xumi-ir-v1", "xumi-ir-v2")
PROJECT_FORMATS = ("xumi-project-v1", "xumi-project-v2")
SIGNATURE_FORMATS = ("xumi-signature-v1", "xumi-signature-v2")


def hierarchy(ir):
    """Read a standalone module or a project's table without rewriting its types."""
    if ir["format"] in MODULE_FORMATS:
        return ir["module"], {ir["module"]: ir}
    if ir["format"] not in PROJECT_FORMATS:
        raise ValueError("unsupported IR format")
    definitions = ir["definitions"]
    for name, unit in definitions.items():
        if unit["format"] not in MODULE_FORMATS:
            raise ValueError(f"unsupported IR format in {name}")
    return ir["top"], definitions
