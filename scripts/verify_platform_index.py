"""Require all five supported Linux platform manifests before promoting an index."""

import argparse
import json
import re
import subprocess
import sys

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
PLATFORMS = {"amd64", "arm64", "arm/v7", "arm/v6", "386"}


def inspect(ref, output):
    command = ["docker", "buildx", "imagetools", "inspect", ref]
    command.extend(["--raw"] if output == "raw" else ["--format", "{{json .Manifest}}"])
    return json.loads(subprocess.check_output(command, text=True, timeout=60))


def verify(image, tag, run_id=None):
    digest = inspect(f"{image}:{tag}", "descriptor")["digest"]
    if not DIGEST.fullmatch(digest):
        raise ValueError(f"Invalid index digest: {digest}")
    index = inspect(f"{image}@{digest}", "raw")
    if run_id is not None and index.get("annotations", {}).get("io.hass.build.run") != run_id:
        raise ValueError("Candidate index does not match the candidate workflow run")

    sources = {}
    for entry in index.get("manifests", []):
        platform = entry.get("platform", {})
        arch = platform.get("architecture")
        os = platform.get("os")
        if (os, arch) == ("unknown", "unknown"):
            continue  # Ignore OCI attestation descriptors.
        variant = platform.get("variant")
        if arch == "arm64" and variant == "v8":
            variant = None
        name = f"{arch}/{variant}" if variant else arch
        if os != "linux" or name not in PLATFORMS or name in sources:
            raise ValueError(f"Unexpected or duplicate platform: {os}/{name}")
        child = entry["digest"]
        if not DIGEST.fullmatch(child) or child in sources.values():
            raise ValueError(f"Invalid or duplicate child digest for {name}: {child}")
        sources[name] = child

    if missing := PLATFORMS - sources.keys():
        raise ValueError(f"Missing platforms: {', '.join(sorted(missing))}")
    for name, child in sources.items():
        try:
            manifest = inspect(f"{image}@{child}", "raw")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise ValueError(f"Child manifest for {name} is unavailable: {child}") from error
        if not DIGEST.fullmatch(manifest.get("config", {}).get("digest", "")) or not isinstance(
            manifest.get("layers"), list
        ):
            raise ValueError(f"Child for {name} is not an image manifest: {child}")
    return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="Registry and repository, without a tag")
    parser.add_argument("tag")
    parser.add_argument("--run-id", help="Require the builder's index run annotation")
    args = parser.parse_args()
    try:
        print(verify(args.image, args.tag, args.run_id))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        print(f"Index verification failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
