"""Runs the shell steps of the composite actions as the runner would: the
`run` block with the inputs in the environment and GITHUB_ACTION_PATH set."""

import json
import os
import subprocess
import textwrap
import unittest
from pathlib import Path

from tests import support

ACTIONS = Path(__file__).resolve().parent.parent / "actions"


def run_block(action: str) -> str:
    """The `run` script of the action's only step: a one-line value or a `|` block, dedented."""
    lines = (ACTIONS / action / "action.yml").read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip().startswith("run:"))
    value = lines[start].strip()[len("run:") :].strip()
    if value != "|":
        return value
    indent = len(lines[start]) - len(lines[start].lstrip())
    block = []
    for line in lines[start + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        block.append(line)
    return textwrap.dedent("\n".join(block))


class RunBlockTest(unittest.TestCase):
    def test_one_line_and_block_scripts_are_read(self):
        self.assertIn("check_plugin_abi.py", run_block("check-plugin-abi"))
        self.assertIn("args=()", run_block("plugin-manifest"))


class PluginManifestActionTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)
        self.work = self.root / "work"
        (self.work / "dist").mkdir(parents=True)
        (self.work / "plugin-variants").mkdir()
        support.write(self.work / "dist" / "hello_runner-x86_64-linux.so", support.elf())
        (self.work / "plugin-variants" / "hello.json").write_text(json.dumps(support.plugin_variants()))
        self.inputs = {
            "DEFINITIONS": "plugin-variants/*.json",
            "TAG": "v0.2.0",
            "DIST": "dist",
            "OUTPUT_DIR": str(self.root / "manifests"),
            "DEFINITION": "",
            "OUTPUT": "",
        }

    def run_action(self, **overrides) -> subprocess.CompletedProcess:
        env = {**os.environ, **self.inputs, **overrides, "GITHUB_ACTION_PATH": str(ACTIONS / "plugin-manifest")}
        return subprocess.run(
            ["bash", "-c", run_block("plugin-manifest")], cwd=self.work, env=env, capture_output=True, text=True, check=False
        )

    def test_the_manifests_are_written_to_output_dir(self):
        result = self.run_action()
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads((self.root / "manifests" / "jobworkerp-plugin.hello.json").read_text())
        self.assertEqual(manifest["version"], "0.2.0")

    def test_inputs_left_out_or_mixed_are_refused(self):
        for overrides in ({"OUTPUT_DIR": ""}, {"DIST": ""}, {"TAG": ""}, {"OUTPUT_DIR": "", "OUTPUT": "out.json"},
                          {"DEFINITION": "plugin-variants/hello.json"}, {"DEFINITIONS": ""}):
            with self.subTest(overrides=overrides):
                result = self.run_action(**overrides)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(list(self.root.rglob("jobworkerp-plugin.*.json")), [])
                self.assertFalse((self.root / "manifests").exists())


if __name__ == "__main__":
    unittest.main()
