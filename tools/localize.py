"""Export and validate plain UTF-8 JSON catalogs for the converter CLI."""

import argparse
import ast
from collections import Counter
import json
import os
from pathlib import Path
from string import Formatter
import tempfile
import unicodedata


SOURCE = Path(__file__).resolve().parents[1] / "ps2wii.py"
_catalog = {}


def messages():
    """Only explicit static messages are eligible for community translation."""
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    result = set()
    for call in ast.walk(tree):
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "msg":
            if not call.args or not isinstance(call.args[0], ast.Constant) or not isinstance(call.args[0].value, str):
                raise ValueError(f"Expected literal UI message on line {call.lineno}")
            result.add(call.args[0].value)
    return sorted(result)


def signature(text):
    fields = Counter()
    for _, name, spec, conversion in Formatter().parse(text):
        if name is None:
            continue
        if not name.isidentifier() or "{" in spec or "}" in spec:
            raise ValueError(f"Invalid placeholder {name!r}")
        fields[name, spec, conversion] += 1
    return fields


def _distinct(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError(f"Duplicate translation key {key!r}")
        data[key] = value
    return data


def read_catalog(path):
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_distinct)
    if not isinstance(raw, dict):
        raise ValueError("Expected a JSON object with English keys and translated values")
    allowed = set(messages())
    valid = {}
    for key, value in raw.items():
        if key not in allowed or not isinstance(value, str):
            raise ValueError(f"Unknown message or invalid translation for {key!r}")
        if not value.strip():
            continue
        # Prevent terminal escape sequences and argparse's percent expansion.
        if "%" in value or any(unicodedata.category(c) in {"Cc", "Cs"} for c in value):
            raise ValueError(f"Invalid formatting in translation of {key!r}")
        if signature(value) != signature(key):
            raise ValueError(f"Translation must preserve placeholders for {key!r}")
        valid[key] = value
    return valid


def configure(path=None):
    global _catalog
    _catalog = read_catalog(path) if path else {}


def msg(english, **fields):
    return _catalog.get(english, english).format(**fields)


def build(output, source=None):
    catalog = read_catalog(source) if source else {text: text for text in messages()}
    if source and Path(source).resolve() == output.resolve():
        raise ValueError("Choose a different output path to preserve the input catalog")
    output.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(catalog, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as tmp:
        name = Path(tmp.name)
    try:
        name.write_text(data, encoding="utf-8")
        os.replace(name, output)
    finally:
        name.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("export").add_argument("output", type=Path)
    translate = commands.add_parser("build")
    translate.add_argument("source", type=Path)
    translate.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        build(args.output, getattr(args, "source", None))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
