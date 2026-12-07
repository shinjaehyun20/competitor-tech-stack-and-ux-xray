"""Read statically identifiable request expressions from JavaScript syntax trees."""

import re
from urllib.parse import parse_qsl, quote, urljoin, urlsplit, urlunsplit

from tree_sitter import Language, Parser, Query, QueryCursor
import tree_sitter_javascript

_LANGUAGE = Language(tree_sitter_javascript.language())
_CALLS = Query(_LANGUAGE, "(call_expression) @call")
_NEW = Query(_LANGUAGE, "(new_expression) @new")
_HEADER_BINDINGS = Query(_LANGUAGE, """
    [
      (variable_declarator name: (identifier) value: (object))
      (assignment_expression left: (member_expression object: (identifier) property: (property_identifier)))
    ] @binding
""")
_AUTH_NAMES = {
    name.lower(): name
    for name in (
        "Authorization", "Proxy-Authorization", "X-API-Key", "API-Key",
        "X-Auth-Token", "X-Access-Token", "X-CSRF-Token", "X-XSRF-Token",
    )
}
_GLOBAL = {"window", "self", "globalThis"}
_SCOPE_TYPES = {
    "function_declaration", "function_expression", "arrow_function",
    "method_definition", "generator_function", "generator_function_declaration", "program",
}


def auth_name(name):
    return _AUTH_NAMES.get(name.lower())


def endpoint_pattern(raw, base):
    """Keep path and parameter names, discard fragments, credentials and query values."""
    try:
        parts = urlsplit(urljoin(base, raw))
        if not parts.hostname or "{param}" in parts.hostname or parts.scheme not in {"http", "https"}:
            return None
        host = parts.hostname
        if ":" in host:
            host = f"[{host}]"
        if parts.port is not None:
            host += f":{parts.port}"
        query = "&".join(
            f"{quote(key, safe='')}={{value}}"
            for key in dict.fromkeys(k for k, _ in parse_qsl(parts.query, keep_blank_values=True))
        )
        return urlunsplit((parts.scheme, host, parts.path or "/", query, ""))
    except ValueError:
        return None


def _text(node):
    return node.text.decode("utf-8", errors="replace") if node is not None else ""


def _members(node, field):
    container = node.child_by_field_name(field)
    return [n for n in container.named_children if n.type != "comment"] if container else []


def _scope(node):
    while node.parent is not None and node.type not in _SCOPE_TYPES:
        node = node.parent
    return node.id


def _literal(node, depth=0):
    """Resolve only literal fragments and explicit placeholders. Never evaluate code."""
    if node is None or depth > 16:
        return None
    if node.type in {"string", "template_string"}:
        fragments = []
        for part in node.named_children:
            if part.type == "template_substitution":
                fragments.append("{param}")
            elif part.type == "string_fragment":
                fragments.append(_text(part))
            elif part.type == "escape_sequence" and _text(part)[1:] in {"/", "'", '"', "`", "\\"}:
                fragments.append(_text(part)[1:])
            else:
                return None
        return "".join(fragments)
    if node.type == "binary_expression" and _text(node.child_by_field_name("operator")) == "+":
        left = _literal(node.child_by_field_name("left"), depth + 1)
        right = _literal(node.child_by_field_name("right"), depth + 1)
        if left:
            return left + (right if right is not None else "{param}")
    return None


def _properties(node):
    if node is None or node.type != "object":
        return {}
    result = {}
    for member in node.named_children:
        if member.type == "pair":
            key = member.child_by_field_name("key")
            if key is None:
                continue
            name = _literal(key) if key.type == "string" else _text(key)
            result[name] = member.child_by_field_name("value")
        elif member.type == "shorthand_property_identifier":
            result[_text(member)] = member
    return result


def _xhr_constructor(node):
    constructor = node.child_by_field_name("constructor")
    return _text(constructor) in {
        "XMLHttpRequest", "window.XMLHttpRequest", "self.XMLHttpRequest", "globalThis.XMLHttpRequest",
    }


def _xhr_receivers(tree):
    receivers = set()
    for node in QueryCursor(_NEW).captures(tree.root_node).get("new", []):
        if not _xhr_constructor(node):
            continue
        parent = node.parent
        if parent.type == "variable_declarator":
            name = parent.child_by_field_name("name")
        elif parent.type == "assignment_expression" and parent.child_by_field_name("right") == node:
            name = parent.child_by_field_name("left")
        else:
            continue
        if name is not None and name.type == "identifier":
            receivers.add((_scope(parent), _text(name)))
    return receivers


def _auth_fields(node):
    if node is not None and node.type == "new_expression" and _text(node.child_by_field_name("constructor")) == "Headers":
        args = _members(node, "arguments")
        node = args[0] if args else None
    return [auth_name(key) for key in _properties(node) if key and auth_name(key)]


def _header_bindings(tree):
    bound = {}
    for node in QueryCursor(_HEADER_BINDINGS).captures(tree.root_node).get("binding", []):
        if node.type == "variable_declarator":
            variable = node.child_by_field_name("name")
            names = _auth_fields(node.child_by_field_name("value"))
        else:
            member = node.child_by_field_name("left")
            variable = member.child_by_field_name("object")
            names = [auth_name(_text(member.child_by_field_name("property")))]
        for name in names:
            if name:
                key = (_scope(node), _text(variable))
                bound.setdefault(key, []).append((node.start_byte, name, node.start_point.row + 1))
    return bound


def _method(node):
    value = _literal(node) or ""
    return value.upper() if re.fullmatch(r"[a-zA-Z]{1,20}", value) else "미확인"


def requests_in(source, base):
    """Yield (line, transport, method, URL pattern, header names) tuples."""
    tree = Parser(_LANGUAGE).parse(source.encode("utf-8", errors="replace"))
    receivers = _xhr_receivers(tree)
    bound_headers = None
    calls = QueryCursor(_CALLS).captures(tree.root_node).get("call", [])
    for call in sorted(calls, key=lambda node: node.start_byte):
        fn = call.child_by_field_name("function")
        if call.has_error or fn is None or fn.type not in {"identifier", "member_expression"}:
            continue
        receiver = fn.child_by_field_name("object")
        name = _text(fn.child_by_field_name("property")) if receiver else _text(fn)
        if name not in {"fetch", "open", "setRequestHeader"}:
            continue
        args = _members(call, "arguments")
        line = call.start_point.row + 1
        if name == "fetch" and (not receiver or _text(receiver) in _GLOBAL) and args:
            url = _literal(args[0])
            options = args[1] if len(args) > 1 else None
            props = _properties(options)
            has_spread = options and any(n.type == "spread_element" for n in options.named_children)
            known_default = options is None or (options.type == "object" and not has_spread)
            method = _method(props.get("method")) if "method" in props or not known_default else "GET"
            header_arg = props.get("headers")
            headers = [(name, line) for name in _auth_fields(header_arg)]
            if header_arg is not None and header_arg.type in {"identifier", "shorthand_property_identifier"}:
                if bound_headers is None:
                    bound_headers = _header_bindings(tree)
                key = (_scope(call), _text(header_arg))
                headers.extend((name, row) for pos, name, row in sorted(bound_headers.get(key, []))
                               if pos < call.start_byte)
            transport = "fetch"
        elif receiver and (
            (receiver.type == "new_expression" and _xhr_constructor(receiver))
            or (receiver.type == "identifier" and (_scope(call), _text(receiver)) in receivers)
        ):
            if name == "setRequestHeader" and args:
                header = auth_name(_literal(args[0]) or "")
                if header:
                    yield line, "XHR", None, None, [(header, line)]
                continue
            if name != "open" or len(args) < 2:
                continue
            method, url, headers, transport = _method(args[0]), _literal(args[1]), [], "XHR"
        else:
            continue
        pattern = endpoint_pattern(url, base) if url and not url.startswith("{param}") else None
        if pattern or headers:
            yield line, transport, method, pattern, headers
