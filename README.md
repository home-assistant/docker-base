# Home Assistant Base Images

These base images are designed as Docker base images for use with building Home Assistant containers and apps (formerly known as add-ons).
It is recommended to use these as a base for your own Home Assistant apps.

Using these images as a base for other Docker projects is, however, not recommended.

The images include [S6-Overlay](https://github.com/just-containers/s6-overlay), [Bashio](https://github.com/hassio-addons/bashio) and [TempIO](https://github.com/home-assistant/tempio).

## Supported architectures

Images are built for all platforms officially supported by Home Assistant, which are `amd64` and `arm64`.

Beginning with the 2026.03.1 release, all images are published as multi-arch images for these platforms. The old architecture-prefixed images (`aarch64-*`, `amd64-*`) are still available but preferably the multi-arch images should be used.

## Base images

We support versions that are not EOL: https://alpinelinux.org/releases/

| Image | OS | Tags | latest |
|-------|----|------|--------|
| base | Alpine | 3.22, 3.23, 3.24, 3.25 | 3.24 |

### jemalloc

The Alpine-based images ship with jemalloc. To enable it for an application, set the environment variable `LD_PRELOAD="/usr/local/lib/libjemalloc.so.2"` in your Dockerfile or before you start the application.

### Python images

We support the latest 3 releases with the latest 3 Alpine versions.

| Image | OS | Python versions | Tags | latest |
|-------|----|-----------------|------|--------|
| base-python | Alpine | 3.13, 3.14, 3.15 | 3.13-alpine3.22, 3.13-alpine3.23, 3.13-alpine3.24, 3.14-alpine3.22, 3.14-alpine3.23, 3.14-alpine3.24, 3.15-alpine3.22, 3.15-alpine3.23, 3.15-alpine3.24 | 3.14-alpine3.24 |

## Others

### Debian images

We support stable releases and older releases that are still under LTS support (no ELTS): https://www.debian.org/releases/

**Note**: We prefer the Alpine-based version because it's more IoT friendly. In some cases, you need a glibc system like this.

| Image | OS | Tags | latest |
|-------|----|------|--------|
| base-debian | Debian | bookworm, trixie | trixie |

### Ubuntu images

We support stable releases and older releases that are still under LTS support (no ESM or Ubuntu Pro): https://ubuntu.com/about/release-cycle

**Note**: We prefer the Alpine-based version because it's more IoT friendly. In some cases, you need a glibc system like this.

| Image | OS | Tags | latest |
|-------|----|------|--------|
| base-ubuntu | Ubuntu | 22.04, 24.04, 26.04 | 26.04 |

## Building images locally

Docker BuildKit (`docker buildx`) can be used for building the images locally without any extra tooling. Following are examples of building the images for a single (host) architecture.

For a multi-platform build or cross-compilation, use the `--platform` flag with the appropriate target platform. See the official Docker documentation on [multi-platform builds](https://docs.docker.com/build/building/multi-platform/) for more details.

### Examples

Alpine base using the default version from the Dockerfile:

```bash
docker buildx build -t base alpine/
```

To use a specific Alpine base version:

```bash
docker buildx build \
  --build-arg ALPINE_VERSION=3.23 \
  -t base:3.23 \
  alpine/
```

Debian base:

```bash
docker buildx build \
  --build-arg DEBIAN_VERSION=trixie \
  -t base-debian:trixie \
  debian/
```

Ubuntu base:

```bash
docker buildx build \
  --build-arg UBUNTU_VERSION=26.04 \
  -t base-ubuntu:26.04 \
  ubuntu/
```

Python 3.14 image, using the Home Assistant Alpine 3.24 base image from GHCR:

```bash
docker buildx build \
  --build-arg BASE_IMAGE=ghcr.io/home-assistant/base \
  --build-arg BASE_VERSION=3.24 \
  -t base-python:3.14-alpine3.24 \
  python/3.14/
```
