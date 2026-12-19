import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import localize


class CatalogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(localize.configure)
        self.source = Path(directory.name) / "source.json"
        self.built = Path(directory.name) / "translated.json"

    def test_export_every_message_roundtrips_and_matches_arguments(self):
        cli = [sys.executable, "-m", "tools.localize"]
        subprocess.run([*cli, "export", self.source], check=True)
        subprocess.run([*cli, "build", self.source, self.built], check=True)
        self.assertEqual(self.built.read_bytes(), self.source.read_bytes())
        messages = localize.read_catalog(self.built)
        self.assertIn("path to a raw ISO-9660 image", messages)
        tree = ast.parse(localize.SOURCE.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "msg":
                text = node.args[0].value
                fields = {name for name, _, _ in localize.signature(text)}
                self.assertEqual(fields, {kw.arg for kw in node.keywords}, text)
                self.assertEqual(messages[text], text)

    def test_command_line_reload_and_fallback(self):
        key = "path to a raw ISO-9660 image"
        title = "Extracted {count} extension-identified candidates: {output}"
        for value in ["caminho do arquivo ISO", "arquivo de entrada", ""]:
            data = {key: value, title: "{output} contém {count} arquivos"}
            self.source.write_text(json.dumps(data), encoding="utf-8")
            localize.build(self.built, self.source)
            localize.configure(self.built)
            self.assertEqual(localize.msg(title, count=4, output="Pasta"), "Pasta contém 4 arquivos")
            result = subprocess.run([sys.executable, "-X", "utf8", str(localize.SOURCE), "inspect", "--help"],
                                    capture_output=True, encoding="utf-8", check=True,
                                    env={**os.environ, "PS2WII_CATALOG": str(self.built)})
            self.assertIn(value or key, result.stdout)
            self.assertIn("inspect", result.stdout)

    def test_invalid_translation_never_replaces_valid_build(self):
        key = "Extracted PS2 boot executable: assets/game.elf ({address:#010x} entry)"
        localize.build(self.built)
        before = self.built.read_bytes()
        for value in ["", None, "{address}", "{address:#011x}", "{address:#010x} {address:#010x}",
                      "{address.__class__}", "{address!r:#010x}", "{address:{width}}",
                      "%(prog)s {address:#010x}", "\x1b[31m{address:#010x}", "{invalid"]:
            data = {"stale key": value} if value == "" else {key: value}
            self.source.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                localize.build(self.built, self.source)
            self.assertEqual(before, self.built.read_bytes())
        self.source.write_text('{"x":"a","x":"b"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            localize.build(self.built, self.source)
