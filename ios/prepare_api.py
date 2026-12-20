"""Puts shared/openapi.json in a form Apple's generator likes. Reads stdin, writes stdout.

- "this or null" becomes an optional field (left out of `required`), as the generator wants.
- `const` becomes a one-value enum, a choice of string enums becomes one enum, and an untyped
  choice of numbers is a number.
- The enums the spec repeats inline become one shared type each.
- Only 2xx responses: the app handles errors in one place.
- The CSV export is left as raw text.
"""

import json
import sys

spec = json.load(sys.stdin)
NULL = {"type": "null"}
ENUMS = {
    ("upper", "lower", "full", "core"): "Focus",
    ("upper", "lower", "full", "core", "quick", "stretch"): "PlanFocus",
    ("strength", "bursts", "circuit", "primer", "cooldown", "reset"): "ShortStyle",
    ("walk", "easy", "moderate", "hard", "sprint"): "Zone",
    ("easier", "standard", "harder"): "Intensity",
    ("alpha_fit", "peloton"): "OutsideKind",
}


def tidy(node):
    if isinstance(node, list):
        return [tidy(n) for n in node]
    if not isinstance(node, dict):
        return node
    # "a focus or 'any'" (an enum or a const) becomes one enum, not a struct with two optionals.
    options = node.get("anyOf", [])
    if len(options) > 1 and all(o.get("type") == "string" and ("enum" in o or "const" in o) for o in options):
        values = [v for o in node.pop("anyOf") for v in o.get("enum", [o.get("const")])]
        node = {**node, "type": "string", "enum": values}
    # A choice of numbers (step_lb: 2.5, 5 or 10) has no type in the spec; say it's a number.
    if "type" not in node and node.get("enum") and all(isinstance(v, (int, float)) for v in node["enum"]):
        node = {**node, "type": "number"}
    node = {k: tidy(v) for k, v in node.items()}
    if "const" in node:
        node["enum"] = [node.pop("const")]
    for name, schema in node.get("properties", {}).items():
        if NULL in schema.get("anyOf", []):
            rest = [s for s in schema.pop("anyOf") if s != NULL]
            node["properties"][name] = {**schema, **rest[0]} if len(rest) == 1 else {**schema, "anyOf": rest}
            node["required"] = [r for r in node.get("required", []) if r != name]
    if node.get("in") == "query" and NULL in node.get("schema", {}).get("anyOf", []):
        schema = node["schema"]
        rest = [s for s in schema.pop("anyOf") if s != NULL]
        node["schema"] = {**schema, **rest[0]}
    if node.get("type") == "string" and tuple(node.get("enum", ())) in ENUMS:
        return {"$ref": f"#/components/schemas/{ENUMS[tuple(node['enum'])]}"}
    return node


for methods in spec["paths"].values():
    for op in methods.values():
        op["responses"] = {k: v for k, v in op["responses"].items() if k.startswith("2")}
# An operation with no success yet (the recap stub answers 501) stays out until it has one.
spec["paths"] = {
    path: kept
    for path, methods in spec["paths"].items()
    if (kept := {m: op for m, op in methods.items() if op["responses"]})
}
spec = tidy(spec)
for values, name in ENUMS.items():
    spec["components"]["schemas"][name] = {"type": "string", "enum": list(values)}
json.dump(spec, sys.stdout, indent=1)
