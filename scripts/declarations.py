"""Resolve a conservative subset of named declarations. Never evaluate consumer code."""
from importlib import import_module

GRAMMARS = {".cs": "c_sharp", ".dart": "dart", ".rs": "rust", ".js": "javascript", ".mjs": "javascript"}
SCOPES = {"class_declaration", "class_definition", "namespace_declaration", "mod_item",
          "interface_declaration", "struct_declaration", "record_declaration", "trait_item"}
CONTAINERS = {"program", "source_file", "compilation_unit", "export_statement", "declaration_list",
              "class_body", "method_signature", "lexical_declaration", "variable_declaration"}
FUNCTIONS = {"function_item", "function_declaration", "method_definition", "method_declaration",
             "function_signature", "generator_function_declaration"}


def spelling(node):
    return node.text.decode("utf-8") if node is not None else ""


def declarations(node, scope=()):
    kind = node.type
    name = spelling(node.child_by_field_name("name"))
    if kind in SCOPES or kind == "impl_item":
        if kind == "impl_item":
            name = spelling(node.child_by_field_name("type"))
        body = node.child_by_field_name("body")
        if name and body is not None:
            yield from declarations(body, (*scope, name))
    elif kind in CONTAINERS:
        for child in node.named_children:
            if child.type == "file_scoped_namespace_declaration":
                scope = (*scope, spelling(child.child_by_field_name("name")))
            else:
                yield from declarations(child, scope)
    elif kind in FUNCTIONS or kind == "variable_declarator":
        if kind == "method_declaration" and node.child_by_field_name("body") is None:
            return
        if kind == "function_signature":
            parent = node.parent
            header = parent if parent.type == "method_signature" else node
            body = header.next_named_sibling
            while body is not None and body.is_extra:
                body = body.next_named_sibling
            if body is None or body.type != "function_body":
                return
        if kind == "variable_declarator":
            node = node.child_by_field_name("value")
            if node is None or node.type not in {"arrow_function", "function_expression"}:
                return
        if name:
            params = node.child_by_field_name("parameters") or node.child_by_field_name("parameter")
            if params is None:
                params = next((child for child in node.named_children if child.type == "formal_parameter_list"), None)
            yield ".".join((*scope, name)), spelling(params)


def verify_declaration(path, locator):
    grammar = GRAMMARS.get(path.suffix)
    if grammar is None:
        raise ValueError(f"Unsupported trace language: {path.suffix}")
    try:
        from tree_sitter import Language, Parser
        language = Language(import_module("tree_sitter_" + grammar).language())
    except ImportError as exc:
        raise ValueError("Install requirements-trace.txt for non-Python declaration checks") from exc
    tree = Parser(language).parse(path.read_bytes())
    if tree.root_node.has_error:
        raise ValueError(f"Cannot parse {path.name} with the pinned {grammar} grammar")
    matches = [params for name, params in declarations(tree.root_node) if name == locator["symbol"]]
    if "parameters" in locator:
        matches = [params for params in matches if params == locator["parameters"]]
    if len(matches) != 1:
        raise ValueError(f"Missing or ambiguous symbol {locator['symbol']} in {path.name}")
