"""Safely migrate and prune versions from the base image packages."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DAILY_TAG = re.compile(r"(.+-\d{4}\.\d{2})\.\d{2}\.\d+")
MONTHLY_TAG = re.compile(r".+-\d{4}\.\d{2}")
PYTHON_DEV_TAG = re.compile(r"(\d+\.\d+)-dev(?:-\d{4}\.\d{2}(?:\.\d+){0,2})?")
COSIGN_TAG = re.compile(r"sha256-([a-f0-9]{64})(?:\.(sig|att))?")
PINNED_RELEASE_TAG = re.compile(r"^(?!\d+\.\d+-dev(?:-|$)).+-2026\.11\.[01](?:-.+)?$")
SIGSTORE_BUNDLE = "application/vnd.dev.sigstore.bundle.v0.3+json"
PLATFORMS = {
    "amd64": ("amd64", ""),
    "aarch64": ("arm64", ""),
    "armv7": ("arm", "v7"),
    "armhf": ("arm", "v6"),
    "i386": ("386", ""),
}
PLATFORM_TAG_SUFFIX = re.compile(r"-(amd64|aarch64|armv7|armhf|i386)$")


def package_architectures(versions):
    families = {
        "base": versions["alpine"],
        "base-debian": versions["debian"],
        "base-ubuntu": versions["ubuntu"],
        "base-python": versions["alpine"],
    }
    for name, releases in families.items():
        arches = {arch for release in releases for arch in release["architectures"]}
        yield name, sorted(arches)


def version_key(version):
    return tuple(map(int, version.split(".")))


def obsolete_tag(tag, existing_tags, is_python, newest_python, release):
    """Keep aliases and legacy tags without a matching upstream release image."""
    platform = PLATFORM_TAG_SUFFIX.search(tag)
    if platform:
        # Platform aliases are removed only by migrate_packages(), after the
        # new helper packages and root OCI index have been verified together.
        return False
    if PINNED_RELEASE_TAG.fullmatch(tag):
        return False
    dev = PYTHON_DEV_TAG.fullmatch(tag) if is_python else None
    if dev and version_key(dev[1]) < version_key(newest_python):
        return f"{newest_python}-dev-{release}" in existing_tags
    daily = DAILY_TAG.fullmatch(tag)
    month_tag = daily[1] if daily else tag
    month = release.rsplit(".", 1)[0]
    if not MONTHLY_TAG.fullmatch(month_tag) or not month_tag.endswith(f"-{month}"):
        return False
    replacement = f"{month_tag.rsplit('-', 1)[0]}-{release}"
    return replacement in existing_tags


def inspect(reference):
    output = subprocess.check_output(
        ["docker", "buildx", "imagetools", "inspect", "--raw", reference], text=True
    )
    return json.loads(output)


def normalize_digest(value):
    """Return a SHA-256 digest in registry form, or None for other names."""
    if not isinstance(value, str):
        return None
    if re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        return value
    if re.fullmatch(r"sha256-[0-9a-f]{64}", value):
        return "sha256:" + value[7:]
    if re.fullmatch(r"[0-9a-f]{64}", value):
        return "sha256:" + value
    return None


def version_tag_map(versions):
    return {
        tag: normalize_digest(version.get("name"))
        for version in versions
        for tag in tags(version)
    }


def platform_suffix(descriptor):
    platform = descriptor.get("platform") or {}
    os_name = platform.get("os")
    architecture = platform.get("architecture")
    variant = platform.get("variant") or ""
    if os_name != "linux":
        return None
    for arch in PLATFORMS:
        cpu, expected_variant = PLATFORMS[arch]
        if (
            architecture == cpu
            and (not expected_variant or variant == expected_variant)
        ):
            return arch
    return None


def helper_package_name(family, arch):
    """Return the public technical package for one architecture."""
    return f"{arch}-home-assistant-{family}"


def is_platform_alias(tag):
    return PLATFORM_TAG_SUFFIX.search(tag) is not None


def version_snapshot(version):
    return (
        version.get("id"),
        version.get("name"),
        tuple(sorted(tags(version))),
    )


def package_snapshot(versions):
    return tuple(sorted(version_snapshot(version) for version in versions))


def manifest_platform_digests(manifest, arches):
    """Map supported Linux architectures in an OCI index to their digests."""
    result = {}
    for descriptor in manifest.get("manifests", []):
        arch = platform_suffix(descriptor)
        digest = normalize_digest(descriptor.get("digest"))
        if arch in arches and digest:
            if arch in result and result[arch] != digest:
                return None
            result[arch] = digest
    return result


def verify_family(owner, family, arches, root_versions, helper_versions):
    """Verify that a root tag and every helper tag describe the same index."""
    root_name = f"home-assistant-{family}"
    root_repository = f"ghcr.io/{owner.lower()}/{root_name}"
    root_digests = version_tag_map(root_versions)
    helper_digests = {
        arch: version_tag_map(helper_versions[arch]) for arch in arches
    }
    root_tags = {
        tag for tag in collect_tags(root_versions)
        if not is_platform_alias(tag) and not COSIGN_TAG.fullmatch(tag)
    }
    verified = set()
    for tag in sorted(root_tags):
        if any(tag not in helper_digests[arch] for arch in arches):
            continue
        manifest = inspect(f"{root_repository}:{tag}")
        platform_digests = manifest_platform_digests(manifest, arches)
        if not platform_digests:
            continue
        if all(platform_digests.get(arch) == helper_digests[arch][tag] for arch in arches):
            verified.add(tag)

    if "latest" in root_tags and "latest" not in verified:
        print(f"{root_name}: latest is not verified against every helper package", flush=True)
        return set()
    if not verified:
        print(f"{root_name}: no root tag could be verified against helper packages", flush=True)
    return verified


def verify_root_family(owner, family, arches, root_versions):
    """Verify a root-only OCI layout without architecture helper packages."""
    root_name = f"home-assistant-{family}"
    root_repository = f"ghcr.io/{owner.lower()}/{root_name}"
    root_tags = {
        tag for tag in collect_tags(root_versions)
        if not is_platform_alias(tag) and not COSIGN_TAG.fullmatch(tag)
    }
    required = [arch for arch in arches if arch in {"amd64", "aarch64"}]
    if not required:
        required = list(arches)
    verified = set()
    for tag in sorted(root_tags):
        manifest = inspect(f"{root_repository}:{tag}")
        platform_digests = manifest_platform_digests(manifest, arches)
        if platform_digests and all(arch in platform_digests for arch in required):
            verified.add(tag)

    if "latest" in root_tags and "latest" not in verified:
        print(f"{root_name}: latest is not a verified multi-arch index", flush=True)
        return set()
    if not verified:
        print(f"{root_name}: no root tag could be verified", flush=True)
    return verified


def migrate_root_family(owner, family, arches, root_versions):
    """Prune a root-only package while preserving OCI index children."""
    root_name = f"home-assistant-{family}"
    root_endpoint = versions_endpoint(owner, root_name)
    verified_tags = verify_root_family(owner, family, arches, root_versions)
    if not verified_tags:
        print(f"{root_name}: migration not verified; no versions will be deleted", flush=True)
        return False

    snapshot = package_snapshot(root_versions)
    refreshed = list_versions(root_endpoint)
    if package_snapshot(refreshed) != snapshot:
        print(f"{root_name}: tags/digests changed during verification; skipping deletion", flush=True)
        return False

    referenced = {
        digest for digest in version_tag_map(refreshed).values() if digest
    }
    repository = f"ghcr.io/{owner.lower()}/{root_name}"
    for tag in sorted(verified_tags):
        manifest = inspect(f"{repository}:{tag}")
        for descriptor in manifest.get("manifests", []):
            digest = normalize_digest(descriptor.get("digest"))
            if digest:
                referenced.add(digest)

    alias_candidates = [
        version for version in refreshed
        if tags(version) and all(is_platform_alias(tag) for tag in tags(version))
    ]
    for version in alias_candidates:
        if delete_version_if_unchanged(root_endpoint, version):
            print(f"{root_name}: removed platform aliases {', '.join(tags(version))}", flush=True)

    for version in refreshed:
        digest = normalize_digest(version.get("name"))
        if tags(version) or not digest or digest in referenced:
            continue
        if delete_version_if_unchanged(root_endpoint, version, require_no_tags=True):
            print(f"{root_name}: removed unreferenced digest {digest}", flush=True)
    return True


def delete_version_if_unchanged(endpoint, version, *, require_no_tags=False):
    """Delete a package version only after an immediate tag/digest re-check."""
    url = f"{endpoint}/{version['id']}"
    current = request(url)
    if not current or version_snapshot(current) != version_snapshot(version):
        print(f"{endpoint}: version {version.get('id')} changed; keeping it", flush=True)
        return False
    if require_no_tags and tags(current):
        print(f"{endpoint}: version {version.get('id')} gained tags; keeping it", flush=True)
        return False
    request(url, "DELETE")
    return True


def migrate_family(owner, family, arches):
    """Remove old root aliases and SHA-only versions after safe verification."""
    root_name = f"home-assistant-{family}"
    root_endpoint = versions_endpoint(owner, root_name)
    root_versions = list_versions(root_endpoint)
    if not root_versions:
        print(f"{root_name}: no package versions found", flush=True)
        return False

    helper_versions = {
        arch: list_versions(versions_endpoint(owner, helper_package_name(family, arch)))
        for arch in arches
    }
    if all(not helper_versions[arch] for arch in arches):
        return migrate_root_family(owner, family, arches, root_versions)
    if any(not helper_versions[arch] for arch in arches):
        print(f"{root_name}: helper package set is incomplete; skipping migration", flush=True)
        return False

    verified_tags = verify_family(owner, family, arches, root_versions, helper_versions)
    if not verified_tags:
        print(f"{root_name}: migration not verified; no versions will be deleted", flush=True)
        return False

    package_versions = {root_name: root_versions}
    package_versions.update({helper_package_name(family, arch): helper_versions[arch] for arch in arches})
    snapshots = {name: package_snapshot(items) for name, items in package_versions.items()}

    # Re-list every package immediately before planning deletions. Any change
    # means a concurrent publish is in progress, so this family is untouched.
    refreshed = {
        name: list_versions(versions_endpoint(owner, name))
        for name in package_versions
    }
    if any(package_snapshot(refreshed[name]) != snapshots[name] for name in package_versions):
        print(f"{root_name}: tags/digests changed during verification; skipping deletion", flush=True)
        return False

    referenced_by_package = {
        name: {
            digest for digest in version_tag_map(items).values() if digest
        }
        for name, items in refreshed.items()
    }
    # The root OCI index references one platform manifest per architecture.
    # GHCR stores those child manifests in the root package too, even though
    # they also have tags in the architecture helper packages. Deleting their
    # untagged root-package versions leaves a valid-looking index whose pulls
    # fail with MANIFEST_UNKNOWN.
    repository = f"ghcr.io/{owner.lower()}/{root_name}"
    for tag in sorted(verified_tags):
        manifest = inspect(f"{repository}:{tag}")
        for descriptor in manifest.get("manifests", []):
            digest = normalize_digest(descriptor.get("digest"))
            if digest:
                referenced_by_package[root_name].add(digest)

    # The old workflow created one tagged package version per platform alias.
    # Delete only versions containing aliases and never a version that also
    # carries a canonical tag.
    alias_candidates = [
        version for version in refreshed[root_name]
        if tags(version) and all(is_platform_alias(tag) for tag in tags(version))
    ]
    for version in alias_candidates:
        if delete_version_if_unchanged(root_endpoint, version):
            print(f"{root_name}: removed platform aliases {', '.join(tags(version))}", flush=True)

    for name, items in refreshed.items():
        endpoint = versions_endpoint(owner, name)
        for version in items:
            digest = normalize_digest(version.get("name"))
            if tags(version) or not digest or digest in referenced_by_package[name]:
                continue
            if delete_version_if_unchanged(endpoint, version, require_no_tags=True):
                print(f"{name}: removed unreferenced digest {digest}", flush=True)
    return True


def migrate_packages(owner, versions):
    """Migrate every root/helper family, never creating platform aliases."""
    for family, arches in package_architectures(versions):
        migrate_family(owner, family, arches)


def cosign_sidecar(repository, tag, read_manifest=inspect):
    """Return the bundle digests for a verified Cosign sidecar, or None."""
    match = COSIGN_TAG.fullmatch(tag)
    if not match:
        return None
    manifest = read_manifest(f"{repository}:{tag}")
    if match[2]:
        layer_type = {
            "sig": "application/vnd.dev.cosign.simplesigning.v1+json",
            "att": "application/vnd.dsse.envelope.v1+json",
        }[match[2]]
        layers = manifest.get("layers", [])
        if layers and all(layer.get("mediaType") == layer_type for layer in layers):
            return []
        return None

    descriptors = manifest.get("manifests", [])
    if not descriptors:
        return None
    digests = []
    for descriptor in descriptors:
        digest = descriptor["digest"]
        bundle = read_manifest(f"{repository}@{digest}")
        if (
            bundle.get("artifactType") != SIGSTORE_BUNDLE
            or bundle.get("subject", {}).get("digest") != f"sha256:{match[1]}"
        ):
            return None
        digests.append(digest)
    return digests


def request(url, method="GET"):
    headers = {
        "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    for attempt in range(8):
        try:
            with urlopen(Request(url, method=method, headers=headers), timeout=30) as response:
                if method == "GET":
                    return json.load(response)
            # Space out registry mutations during the initial migration.
            time.sleep(1)
            return None
        except HTTPError as error:
            retry_after = error.headers.get("Retry-After")
            exhausted = error.headers.get("X-RateLimit-Remaining") == "0"
            limited = error.code == 429 or (
                error.code == 403 and (retry_after or exhausted or b"rate limit" in error.read().lower())
            )
            if not limited or attempt == 7:
                raise
            delay = 60 * 2**attempt
            if retry_after:
                delay = max(delay, int(retry_after))
            elif exhausted:
                delay = max(delay, int(error.headers["X-RateLimit-Reset"]) - int(time.time()) + 1)
            print(f"GitHub Packages rate limit, retrying in {delay}s", flush=True)
            time.sleep(delay)


def list_versions(endpoint):
    versions = []
    page = 1
    while True:
        try:
            batch = request(f"{endpoint}?per_page=100&page={page}")
        except HTTPError as error:
            if page == 1 and error.code == 404:
                return []
            raise
        versions.extend(batch)
        if len(batch) < 100:
            return versions
        page += 1


def prune(owner, name, newest_python, release, replacement_tags=None, retire_package=False):
    endpoint = versions_endpoint(owner, name)
    versions = list_versions(endpoint)
    if not versions:
        return True
    existing_tags = collect_tags(versions) if replacement_tags is None else replacement_tags
    if not any(tag.endswith(f"-{release}") for tag in existing_tags):
        print(f"{name}: waiting for a release image", flush=True)
        return False
    repository = f"ghcr.io/{owner.lower()}/{name}"
    is_python = name.endswith("base-python")
    if retire_package:
        legacy_tags = collect_tags(versions)
        sidecar_tags = {tag for tag in legacy_tags if COSIGN_TAG.fullmatch(tag)}
        covered = all(
            tag in existing_tags or obsolete_tag(tag, existing_tags, is_python, newest_python, release)
            for tag in legacy_tags - sidecar_tags
        )
        if (
            legacy_tags
            and covered
            and all(cosign_sidecar(repository, tag) is not None for tag in sorted(sidecar_tags))
            and legacy_tags == collect_tags(list_versions(endpoint))
        ):
            print(f"{name}: removing the legacy package after verifying its replacements", flush=True)
            try:
                request(endpoint.removesuffix("/versions"), "DELETE")
            except HTTPError as error:
                if error.code not in (400, 422):
                    raise
                print(f"{name}: GitHub refused package deletion, pruning obsolete versions individually", flush=True)
            else:
                return True
    candidates = []
    bundle_digests = set()
    for version in versions:
        version_tags = tags(version)
        if not version_tags:
            continue
        if all(obsolete_tag(tag, existing_tags, is_python, newest_python, release) for tag in version_tags):
            candidates.append(version)
        elif all(COSIGN_TAG.fullmatch(tag) for tag in version_tags):
            sidecars = [cosign_sidecar(repository, tag) for tag in version_tags]
            if all(sidecar is not None for sidecar in sidecars):
                candidates.append(version)
                bundle_digests.update(digest for sidecar in sidecars for digest in sidecar)
    candidates.extend(
        version for version in versions
        if not tags(version) and version["name"] in bundle_digests
    )

    for version in candidates:
        url = f"{endpoint}/{version['id']}"
        current = request(url)
        if set(tags(current)) != set(tags(version)):
            print(f"{name}: tags changed for version {version['id']}, keeping it", flush=True)
            continue
        print(f"{name}: removing {', '.join(tags(version)) or version['name']}", flush=True)
        request(url, "DELETE")
    return False


def versions_endpoint(owner, name):
    return f"{os.environ['GITHUB_API_URL']}/users/{owner}/packages/container/{name}/versions"


def collect_tags(versions):
    return {tag for version in versions for tag in tags(version)}


def tags(version):
    return version["metadata"]["container"]["tags"]


def public_tags(owner, name):
    repository = f"{owner.lower()}/{name}"
    query = urlencode({"service": "ghcr.io", "scope": f"repository:{repository}:pull"})
    try:
        with urlopen(f"https://ghcr.io/token?{query}", timeout=30) as response:
            token = json.load(response)["token"]
        request = Request(
            f"https://ghcr.io/v2/{repository}/tags/list?n=1000",
            headers={"Authorization": f"Bearer {token}"},
        )
        with urlopen(request, timeout=30) as response:
            return set(json.load(response).get("tags") or [])
    except HTTPError as error:
        if error.code in (401, 403, 404):
            print(f"{name}: replacement is not publicly pullable (HTTP {error.code})", flush=True)
            return set()
        raise


def platform_tags(repository, release_tags, arches, read_manifest=inspect):
    replacements = {arch: set() for arch in arches}
    for tag in sorted(release_tags):
        manifest = read_manifest(f"{repository}:{tag}")
        for descriptor in manifest.get("manifests", []):
            platform = descriptor.get("platform", {})
            if platform.get("os") != "linux":
                continue
            for arch in arches:
                cpu, variant = PLATFORMS[arch]
                if platform.get("architecture") == cpu and (not variant or platform.get("variant") == variant):
                    replacements[arch].add(tag)
    return replacements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--migrate",
        action="store_true",
        help="verify the new root/helper layout and remove old aliases and SHA-only versions",
    )
    # Keep the old spelling for operators with an already queued workflow run;
    # it now performs the safe migration and never creates aliases.
    parser.add_argument("--reconcile", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    owner = os.environ["GITHUB_REPOSITORY_OWNER"]
    versions = json.loads(Path("versions.json").read_text(encoding="utf-8"))
    if args.migrate or args.reconcile:
        migrate_packages(owner, versions)
        return

    release = os.environ["CURRENT_RELEASE"]
    newest_python = max((release["version"] for release in versions["python"]), key=version_key)
    for old_name, arches in package_architectures(versions):
        new_name = f"home-assistant-{old_name}"
        replacements = public_tags(owner, new_name)
        if not any(tag.endswith(f"-{release}") for tag in replacements):
            continue
        by_platform = platform_tags(f"ghcr.io/{owner.lower()}/{new_name}", replacements, arches)
        legacy_platforms_retired = True
        for arch in arches:
            # Retire packages from the former layout (arch-base), while
            # retaining the new clear-text helper packages as build inputs.
            retired = prune(owner, f"{arch}-{old_name}", newest_python, release, by_platform[arch], retire_package=True)
            legacy_platforms_retired = legacy_platforms_retired and retired
            prune(owner, helper_package_name(old_name, arch), newest_python, release, replacements)
        prune(owner, old_name, newest_python, release, replacements, retire_package=legacy_platforms_retired)
        prune(owner, new_name, newest_python, release)


if __name__ == "__main__":
    main()
