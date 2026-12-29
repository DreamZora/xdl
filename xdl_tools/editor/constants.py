"""Index local compile-time names in a module body already accepted by Rust."""

from .syntax import OPERANDS, declarations, instance_type


EXPRESSIONS = OPERANDS | {"where", "in", "if", "return", "depth"}


def _return_keyword(names, start, end):
    # Functions contain let equations followed by one return expression.
    # 'return' itself can be a name (including the final operand of a let).
    for i in range(start, end):
        if names[i] == "return" and names[i-1] not in OPERANDS and names[i-1] not in (".", "let"):
            return i
    raise ValueError("missing function return")


def bindings(text, tokens, module, type_args=(), array_sites=()):
    """Yield (token, defining token, role); a function's arguments are private."""
    names = [s.name for s in tokens] + ["", ""]
    if not any(marker in names for marker in ("const", "pos", "struct", "enum", "array", "type", "interface")):
        return

    # Gather declarations first: a signature can call a later function or
    # query a later layout. A checked constant function has a flat body.
    sites = [(s.name, s.row, s.column) for s in tokens]
    excluded = set()
    constants, types, functions, interfaces = {}, {}, {}, {}
    arrays = {s.name: s for s in array_sites}
    unchecked = set()
    scopes = {}
    scope = None
    for i, kind, _, _ in declarations(text, sites):
        if i <= module:
            continue
        if scope is not None and i >= end:
            scope = None
        site = tokens[i]
        excluded.add(site)
        if site.name in arrays and arrays[site.name] != site:
            # A function argument or inactive branch can have the same spelling.
            del arrays[site.name]
        # An unselected branch may legally contain a declaration shadowing
        # an outer value. Do not index ambiguous references in that module.
        if scope is None and kind in ("for", "let", "inst"):
            unchecked.add(site.name)
        if kind == "inst":
            _, qualifier, callee = instance_type(tokens, i)
            excluded.add(callee)
            if qualifier:
                excluded.add(qualifier)
        elif kind in ("struct", "enum", "array", "interface"):
            excluded.add(tokens[i - 1])
            if kind == "interface":
                interfaces[site.name] = site
                yield site, site, "interface"
            else:
                types[site.name] = site
                yield site, site, "type"
        elif kind == "type_param":
            excluded.add(tokens[i + 2])  # contextual 'type', not a local type name
            types[site.name] = site
            yield site, site, "type_param"
        elif kind == "fn":
            excluded.add(tokens[i - 1])
            body = names.index("{", i)
            end = names.index("}", body)
            excluded.add(tokens[_return_keyword(names, body + 1, end)])
            if names[i-2] == "const":
                functions[site.name] = site
                yield site, site, "const_fn"
                scope = {}
                scopes[i] = scope
                scopes[end] = None
                excluded.update(tokens[i + 1:body])
        elif kind in ("for", "sink", "source"):
            excluded.add(tokens[i - 1])
            if kind != "for":
                yield site, site, "endpoint"
        elif kind in ("const", "param"):
            constants[site.name] = site, kind
        elif scope is not None and kind in ("(", ",", "let"):
            scope[site.name] = site
            yield site, site, "local"

    for name in unchecked:
        constants.pop(name, None)
    for site, role in constants.values():
        yield site, site, role
    for site in arrays.values():
        yield site, site, "array_value"

    scope = None
    for i in range(module + 1, len(tokens)):
        if i in scopes:
            scope = scopes[i]
        site = tokens[i]
        prev, name, following = names[i-1:i+2]
        # Never treat a member label, instance type, or argument key as a
        # constant use. The same exclusions apply inside static branches.
        if site in excluded or (prev not in EXPRESSIONS and prev != "->"):
            continue
        if prev == "->" and names[i-2] != ")":
            continue  # connect destination, not a function result type
        # A local record may still be named sint; sint[W] is a built-in type.
        if name == "sint" and following == "[":
            continue
        if following == "(" and name in functions:
            # These are timing declarations, not calls to local functions.
            if name in ("period", "hz") and prev == "=" and names[i-3] == "clock":
                continue
            if name == "frequency" and prev == "==" and names[i-6:i-3] == ["require", "hz", "("]:
                continue
            yield site, functions[name], "const_fn"
        elif scope is not None:
            if name in scope and following != "(":
                yield site, scope[name], "local"
        elif name in interfaces and prev == ":" and names[i-3] in ("source", "sink"):
            yield site, interfaces[name], "interface"
        elif name in types and (site in type_args or following in ("(", ".") or prev in (":", "->")
                                or names[i-2:i] == ["$packed_width", "("]):
            yield site, types[name], "type"
        elif name in arrays and (following == "[" or names[i-2] in ("in_bounds", "pack")):
            yield site, arrays[name], "array_value"
        elif name in constants and following not in ("(", ".", "="):
            yield site, *constants[name]
