"""Keeps the published JSON Schemas in step with registry_tools/rules.py.

fastjsonschema is installed only in CI (pinned with hashes); set
REGISTRY_REQUIRE_JSONSCHEMA=1 there so that a missing package fails instead of
skipping.
"""

import json
import os
import unittest
from pathlib import Path

from registry_tools import rules
from tests import support

try:
    import fastjsonschema
except ImportError:  # pragma: no cover - depends on the environment
    fastjsonschema = None

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = bool(os.environ.get("REGISTRY_REQUIRE_JSONSCHEMA"))


def load_schema(name):
    return fastjsonschema.compile(json.loads((ROOT / "schema" / name).read_text()))


@unittest.skipUnless(fastjsonschema or REQUIRED, "fastjsonschema is not installed")
class SchemaTest(unittest.TestCase):
    def setUp(self):
        self.registry = load_schema("registry.v1.schema.json")
        self.manifest = load_schema("plugin-manifest.v1.schema.json")

    def accepts(self, validate, value):
        try:
            validate(value)
            return True
        except fastjsonschema.JsonSchemaException:
            return False

    def test_valid_documents_pass_both(self):
        for value in (support.index(), support.index(support.plugin()), json.loads((ROOT / "registry/v1/index.json").read_text())):
            self.assertEqual(rules.index_errors(value), [])
            self.assertTrue(self.accepts(self.registry, value))
        manifest = support.manifest()
        self.assertEqual(rules.manifest_errors(manifest), [])
        self.assertTrue(self.accepts(self.manifest, manifest))

    def test_requirements_pass_both(self):
        cases = (
            ("accelerator", {"type": "nvidia_cuda", "min_driver_version": "580", "cuda_runtime": "13"}),
            ("requires", {"x86_64_level": "v3"}),
        )
        for key, requirement in cases:
            with self.subTest(key=key, requirement=requirement):
                plugin = support.plugin()
                plugin["versions"][0]["variants"][0][key] = requirement
                value = support.index(plugin)
                self.assertEqual(rules.index_errors(value), [])
                self.assertTrue(self.accepts(self.registry, value))
                manifest = support.manifest()
                manifest["variants"][0][key] = requirement
                self.assertEqual(rules.manifest_errors(manifest), [])
                self.assertTrue(self.accepts(self.manifest, manifest))

    def test_shape_errors_are_refused_by_both(self):
        cases = [
            lambda p: p.update(id="Bad"),
            lambda p: p["versions"][0].update(version="v1.0.0"),
            lambda p: p["versions"][0]["variants"][0].update(compression="zstd"),
            lambda p: p["versions"][0]["variants"][0].update(sha256="xyz"),
            lambda p: p["versions"][0]["variants"][0].update(accelerator={"type": "nvidia_cuda", "extra": 1}),
            lambda p: p["versions"][0]["variants"][0].update(accelerator={"type": "nvidia_cuda", "cuda_runtime": "13.0"}),
            lambda p: p["versions"][0]["variants"][0].update(accelerator={"type": "nvidia_cuda", "cuda_runtime": 13}),
            lambda p: p["versions"][0]["variants"][0].update(requires={"min_glibc": "2.35"}),
            lambda p: p["versions"][0]["variants"][0].update(requires={"x86_64_level": "v1"}),
            lambda p: p["versions"][0]["variants"][0].update(requires={"x86_64_level": "v5"}),
            lambda p: p["versions"][0]["variants"][0].update(requires={"x86_64_level": 3}),
            lambda p: p["versions"][0].update(yanked=""),
        ]
        for change in cases:
            plugin = support.plugin()
            change(plugin)
            value = support.index(plugin)
            with self.subTest(change=change):
                self.assertTrue(rules.index_errors(value))
                self.assertFalse(self.accepts(self.registry, value))


if __name__ == "__main__":
    unittest.main()
