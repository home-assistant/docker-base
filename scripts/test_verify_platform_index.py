"""Offline regression tests for the five-platform promotion gate."""

import subprocess
import unittest
from unittest.mock import patch

from verify_platform_index import verify

IMAGE = "ghcr.io/example/home-assistant-base-python"
INDEX = "sha256:" + "a" * 64
TARGET = "3.14-alpine3.25-candidate-123-1"


def registry(platforms, broken=None):
    def manifest(name, value):
        arch, _, variant = name.partition("/")
        return {
            "platform": {"os": "linux", "architecture": arch, "variant": variant},
            "digest": "sha256:" + value * 64,
        }

    descriptors = [manifest(name, str(i)) for i, name in enumerate(platforms, 1)]

    def inspect(ref, mode):
        if ref == f"{IMAGE}:{TARGET}" and mode == "descriptor":
            return {"digest": INDEX}
        if ref == f"{IMAGE}@{INDEX}" and mode == "raw":
            return {"annotations": {"io.hass.build.run": "123"}, "manifests": descriptors}
        if ref == f"{IMAGE}@{descriptors[0]['digest']}" and broken:
            if broken == "missing":
                raise subprocess.CalledProcessError(1, ["docker"])
            return {"manifests": []}
        if any(ref == f"{IMAGE}@{child['digest']}" for child in descriptors) and mode == "raw":
            return {"config": {"digest": INDEX}, "layers": []}
        raise AssertionError(f"Unexpected registry request: {ref} ({mode})")

    return inspect


class IndexVerificationTests(unittest.TestCase):
    platforms = ["amd64", "arm64/v8", "arm/v7", "arm/v6", "386"]

    def test_requires_five_children_in_the_same_repository(self):
        with patch("verify_platform_index.inspect", side_effect=registry(self.platforms)) as reader:
            self.assertEqual(verify(IMAGE, TARGET, "123"), INDEX)
        self.assertEqual(reader.call_count, 7)

    def test_rejects_reduced_index(self):
        with patch("verify_platform_index.inspect", side_effect=registry(self.platforms[:2])):
            with self.assertRaisesRegex(ValueError, "Missing platforms"):
                verify(IMAGE, TARGET)

    def test_rejects_an_unavailable_child(self):
        with patch("verify_platform_index.inspect", side_effect=registry(self.platforms, "missing")):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                verify(IMAGE, TARGET)

    def test_rejects_nested_index_as_child(self):
        with patch("verify_platform_index.inspect", side_effect=registry(self.platforms, "index")):
            with self.assertRaisesRegex(ValueError, "not an image manifest"):
                verify(IMAGE, TARGET)

    def test_rejects_duplicate_platform(self):
        with patch("verify_platform_index.inspect", side_effect=registry(self.platforms + ["386"])):
            with self.assertRaisesRegex(ValueError, "duplicate platform"):
                verify(IMAGE, TARGET)

    def test_rejects_candidate_from_wrong_run(self):
        with patch("verify_platform_index.inspect", side_effect=registry(self.platforms)):
            with self.assertRaisesRegex(ValueError, "does not match"):
                verify(IMAGE, TARGET, "456")
