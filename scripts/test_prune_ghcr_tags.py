import unittest
from unittest.mock import call, patch

import prune_ghcr_tags as cleanup


def package_version(identifier, *tags):
    return {"id": identifier, "name": f"version-{identifier}", "metadata": {"container": {"tags": tags}}}


def digest_version(identifier, digest, *tags):
    return {
        "id": identifier,
        "name": f"sha256:{digest}",
        "metadata": {"container": {"tags": tags}},
    }


class PruneTagsTest(unittest.TestCase):
    def test_preserves_aliases_and_versions_without_replacement(self):
        versions = [
            package_version(1, "3.23", "3.23-2026.11.16.8"),
            package_version(2, "3.23-2026.11.0"),
            package_version(3, "3.23-2026.11.15.7"),
            package_version(4, "3.24-2026.11.15.7"),
        ]
        with (
            patch.dict(cleanup.os.environ, {"GITHUB_API_URL": "https://api.example.test"}),
            patch.object(cleanup, "list_versions", return_value=versions),
            patch.object(cleanup, "request", side_effect=[versions[2], None]) as request,
        ):
            cleanup.prune("owner", "base", "3.15", "2026.11.0")
        endpoint = "https://api.example.test/users/owner/packages/container/base/versions/3"
        self.assertEqual(request.call_args_list, [call(endpoint), call(endpoint, "DELETE")])

    def test_uses_release_tags_from_the_renamed_package_for_cleanup(self):
        old = package_version(3, "3.23-2026.11")
        with (
            patch.dict(cleanup.os.environ, {"GITHUB_API_URL": "https://api.example.test"}),
            patch.object(cleanup, "list_versions", return_value=[old]),
            patch.object(cleanup, "request", side_effect=[old, None]) as request,
        ):
            cleanup.prune("owner", "base", "3.15", "2026.11.0", {"3.23-2026.11.0"})
        endpoint = "https://api.example.test/users/owner/packages/container/base/versions/3"
        self.assertEqual(request.call_args_list, [call(endpoint), call(endpoint, "DELETE")])

    def test_retires_legacy_package_only_after_all_stable_tags_are_replaced(self):
        old = package_version(3, "3.23", "3.23-2026.11.15.7")
        endpoint = "https://api.example.test/users/owner/packages/container/base"
        for replacements, expected in (
            ({"3.23-2026.11.0"}, []),
            ({"3.23", "3.23-2026.11.0"}, [call(endpoint, "DELETE")]),
        ):
            with (
                patch.dict(cleanup.os.environ, {"GITHUB_API_URL": "https://api.example.test"}),
                patch.object(cleanup, "list_versions", return_value=[old]),
                patch.object(cleanup, "request") as request,
            ):
                cleanup.prune("owner", "base", "3.15", "2026.11.0", replacements, retire_package=True)
            self.assertEqual(request.call_args_list, expected)

    def test_retires_older_python_dev_after_the_replacement_exists(self):
        for tag in ("3.9-dev", "3.9-dev-2026.11.16.8", "3.9-dev-2026.11", "3.9-dev-2026.11.0"):
            self.assertTrue(cleanup.obsolete_tag(tag, {"3.15-dev-2026.11.0"}, True, "3.15", "2026.11.0"))
            self.assertFalse(cleanup.obsolete_tag(tag, {"3.15-dev"}, True, "3.15", "2026.11.0"))
        self.assertFalse(cleanup.obsolete_tag("3.15-dev", {"3.15-dev-2026.11.0"}, True, "3.15", "2026.11.0"))

    def test_preserves_existing_release_tags(self):
        for tag in ("3.23-2026.10.3", "3.23-2026.11.0", "3.23-2026.11.1"):
            self.assertFalse(cleanup.obsolete_tag(tag, {"3.23-2026.11.1"}, False, "3.15", "2026.11.1"))

    def test_replacement_only_covers_platforms_present_in_the_image_index(self):
        index = {"manifests": [
            {"platform": {"os": "linux", "architecture": "arm", "variant": "v7"}},
            {"platform": {"os": "linux", "architecture": "arm64", "variant": "v8"}},
            {"platform": {"os": "unknown", "architecture": "unknown"}},
        ]}
        tags = cleanup.platform_tags(
            "ghcr.io/owner/home-assistant-base", {"3.23"}, ["armv7", "armhf", "aarch64"], lambda _: index
        )
        self.assertEqual(tags, {"armv7": {"3.23"}, "armhf": set(), "aarch64": {"3.23"}})

    def test_recognizes_the_bundle_by_type_and_subject(self):
        subject = "sha256:" + "a" * 64
        tag = subject.replace(":", "-")
        digest = "sha256:" + "b" * 64
        repo = "ghcr.io/owner/base"
        manifests = {
            f"{repo}:{tag}": {"manifests": [{"digest": digest}]},
            f"{repo}@{digest}": {
                "artifactType": cleanup.SIGSTORE_BUNDLE,
                "subject": {"digest": subject},
            },
        }
        self.assertEqual(cleanup.cosign_sidecar(repo, tag, manifests.__getitem__), [digest])
        manifests[f"{repo}@{digest}"]["subject"]["digest"] = digest
        self.assertIsNone(cleanup.cosign_sidecar(repo, tag, manifests.__getitem__))

    def test_helper_packages_use_clear_architecture_names(self):
        self.assertEqual(
            cleanup.helper_package_name("base", "amd64"),
            "amd64-home-assistant-base",
        )
        self.assertEqual(
            cleanup.helper_package_name("base-python", "aarch64"),
            "aarch64-home-assistant-base-python",
        )

    def test_migration_keeps_oci_index_children_in_root_package(self):
        root = [
            digest_version(1, "f" * 64, "3.25", "latest", "3.25-2026.11.0", "3.25-2026.11.1"),
            digest_version(2, "c" * 64, "3.24-amd64"),
            digest_version(3, "d" * 64),
            digest_version(4, "a" * 64),
        ]
        helpers = {
            "amd64": [digest_version(10, "a" * 64, "3.25", "latest", "3.25-2026.11.0", "3.25-2026.11.1")],
            "aarch64": [digest_version(11, "b" * 64, "3.25", "latest", "3.25-2026.11.0", "3.25-2026.11.1")],
        }
        packages = {
            "home-assistant-base": root,
            "amd64-home-assistant-base": helpers["amd64"],
            "aarch64-home-assistant-base": helpers["aarch64"],
        }

        def versions(endpoint):
            package = endpoint.split("/packages/container/", 1)[1].split("/versions", 1)[0]
            return packages[package]

        def request_side_effect(url, method="GET"):
            if method == "DELETE":
                return None
            package, identifier = url.split("/packages/container/", 1)[1].split("/versions/", 1)
            return next(version for version in packages[package] if str(version["id"]) == identifier)

        manifests = {
            "ghcr.io/owner/home-assistant-base:3.25": {
                "manifests": [
                    {"digest": "sha256:" + "a" * 64, "platform": {"os": "linux", "architecture": "amd64"}},
                    {"digest": "sha256:" + "b" * 64, "platform": {"os": "linux", "architecture": "arm64"}},
                ]
            },
            "ghcr.io/owner/home-assistant-base:latest": {
                "manifests": [
                    {"digest": "sha256:" + "a" * 64, "platform": {"os": "linux", "architecture": "amd64"}},
                    {"digest": "sha256:" + "b" * 64, "platform": {"os": "linux", "architecture": "arm64"}},
                ]
            },
            "ghcr.io/owner/home-assistant-base:3.25-2026.11.0": {
                "manifests": [
                    {"digest": "sha256:" + "a" * 64, "platform": {"os": "linux", "architecture": "amd64"}},
                    {"digest": "sha256:" + "b" * 64, "platform": {"os": "linux", "architecture": "arm64"}},
                ]
            },
            "ghcr.io/owner/home-assistant-base:3.25-2026.11.1": {
                "manifests": [
                    {"digest": "sha256:" + "a" * 64, "platform": {"os": "linux", "architecture": "amd64"}},
                    {"digest": "sha256:" + "b" * 64, "platform": {"os": "linux", "architecture": "arm64"}},
                ]
            },
        }
        with (
            patch.dict(cleanup.os.environ, {"GITHUB_API_URL": "https://api.example.test"}),
            patch.object(cleanup, "list_versions", side_effect=versions),
            patch.object(cleanup, "inspect", side_effect=manifests.__getitem__),
            patch.object(cleanup, "request", side_effect=request_side_effect) as request,
        ):
            cleanup.migrate_family("owner", "base", ["amd64", "aarch64"])

        deleted = [call.args for call in request.call_args_list if len(call.args) == 2 and call.args[1] == "DELETE"]
        self.assertEqual(
            deleted,
            [
                ("https://api.example.test/users/owner/packages/container/home-assistant-base/versions/2", "DELETE"),
                ("https://api.example.test/users/owner/packages/container/home-assistant-base/versions/3", "DELETE"),
            ],
        )

    def test_root_only_migration_prunes_without_helper_packages(self):
        root = [
            digest_version(1, "f" * 64, "3.25", "latest"),
            digest_version(2, "c" * 64, "3.24-amd64"),
            digest_version(3, "d" * 64),
        ]

        def versions(endpoint):
            package = endpoint.split("/packages/container/", 1)[1].split("/versions", 1)[0]
            return root if package == "home-assistant-base" else []

        def request_side_effect(url, method="GET"):
            if method == "DELETE":
                return None
            identifier = url.rsplit("/", 1)[1]
            return next(version for version in root if str(version["id"]) == identifier)

        manifest = {
            "manifests": [
                {"digest": "sha256:" + "a" * 64, "platform": {"os": "linux", "architecture": "amd64"}},
                {"digest": "sha256:" + "b" * 64, "platform": {"os": "linux", "architecture": "arm64"}},
            ]
        }
        with (
            patch.dict(cleanup.os.environ, {"GITHUB_API_URL": "https://api.example.test"}),
            patch.object(cleanup, "list_versions", side_effect=versions),
            patch.object(cleanup, "inspect", return_value=manifest),
            patch.object(cleanup, "request", side_effect=request_side_effect) as request,
        ):
            cleanup.migrate_family("owner", "base", ["amd64", "aarch64"])

        deleted = [call.args for call in request.call_args_list if len(call.args) == 2 and call.args[1] == "DELETE"]
        self.assertEqual(
            deleted,
            [
                ("https://api.example.test/users/owner/packages/container/home-assistant-base/versions/2", "DELETE"),
                ("https://api.example.test/users/owner/packages/container/home-assistant-base/versions/3", "DELETE"),
            ],
        )

    def test_migration_aborts_when_a_digest_changes_before_delete(self):
        root = [digest_version(1, "f" * 64, "3.25", "latest")]
        changed_root = [digest_version(1, "e" * 64, "3.25", "latest")]
        helper = [digest_version(10, "a" * 64, "3.25", "latest")]
        calls = 0

        def versions(endpoint):
            nonlocal calls
            calls += 1
            if calls == 3:
                return changed_root
            return root if "home-assistant-base" in endpoint and "amd64-" not in endpoint and "aarch64-" not in endpoint else helper

        manifest = {"manifests": [
            {"digest": "sha256:" + "a" * 64, "platform": {"os": "linux", "architecture": "amd64"}},
        ]}
        with (
            patch.dict(cleanup.os.environ, {"GITHUB_API_URL": "https://api.example.test"}),
            patch.object(cleanup, "list_versions", side_effect=versions),
            patch.object(cleanup, "inspect", return_value=manifest),
            patch.object(cleanup, "request") as request,
        ):
            cleanup.migrate_family("owner", "base", ["amd64"])
        self.assertFalse(any(len(call.args) == 2 and call.args[1] == "DELETE" for call in request.call_args_list))


if __name__ == "__main__":
    unittest.main()
