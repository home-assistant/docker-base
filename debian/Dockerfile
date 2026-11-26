ARG BASE_IMAGE=debian
ARG DEBIAN_VERSION=trixie
ARG BUILD_FROM=${BASE_IMAGE}:${DEBIAN_VERSION}-slim
FROM ${BUILD_FROM} AS merge

# Default ENV
ENV \
    LANG="C.UTF-8" \
    DEBIAN_FRONTEND="noninteractive" \
    CURL_CA_BUNDLE="/etc/ssl/certs/ca-certificates.crt" \
    S6_BEHAVIOUR_IF_STAGE2_FAILS=2 \
    S6_CMD_WAIT_FOR_SERVICES_MAXTIME=0 \
    S6_CMD_WAIT_FOR_SERVICES=1 \
    S6_SERVICES_READYTIME=50

SHELL ["/bin/bash", "-o", "pipefail", "-x", "-c"]

ARG BASHIO_REPOSITORY=hassio-addons/bashio
ARG BASHIO_VERSION=0.20.0
ARG S6_OVERLAY_ARCH
ARG S6_OVERLAY_REPOSITORY=just-containers/s6-overlay
ARG S6_OVERLAY_VERSION=3.2.3.2
ARG TEMPIO_ARCH
ARG TEMPIO_REPOSITORY=home-assistant/tempio
ARG TEMPIO_VERSION=2026.07.0

# Sanity check for later steps
ARG TARGETARCH
ARG TARGETVARIANT
RUN \
    if [ -z "${TARGETARCH}" ]; then \
        echo "TARGETARCH is not set, please use Docker BuildKit for the build." && exit 1; \
    fi

# Enable APT cache reuse with BuildKit
RUN \
    rm -f /etc/apt/apt.conf.d/docker-clean

# Base system packages
RUN \
    --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
        bash \
        jq \
        tzdata \
        curl \
        ca-certificates \
        xz-utils \
    && mkdir -p /usr/share/man/man1

# S6-Overlay
ADD --unpack=true "https://github.com/${S6_OVERLAY_REPOSITORY}/releases/download/v${S6_OVERLAY_VERSION}/s6-overlay-noarch.tar.xz" /
ADD --unpack=true "https://github.com/${S6_OVERLAY_REPOSITORY}/releases/download/v${S6_OVERLAY_VERSION}/s6-overlay-symlinks-arch.tar.xz" /
ADD --unpack=true "https://github.com/${S6_OVERLAY_REPOSITORY}/releases/download/v${S6_OVERLAY_VERSION}/s6-overlay-symlinks-noarch.tar.xz" /

# bashio
ADD --unpack=true "https://github.com/${BASHIO_REPOSITORY}/archive/v${BASHIO_VERSION}.tar.gz" /usr/src/bashio

WORKDIR /usr/src/bashio

RUN \
    mv /usr/src/bashio/bashio-*/lib /usr/lib/bashio \
    && ln -s /usr/lib/bashio/bashio /usr/bin/bashio \
    && rm -rf /usr/src/bashio

# Arch-specific downloads (tempio and s6-overlay)
RUN \
    case "${TARGETARCH}" in \
        amd64) \
            S6_OVERLAY_ARCH="${S6_OVERLAY_ARCH:-x86_64}" \
            ;; \
        arm64) \
            S6_OVERLAY_ARCH="${S6_OVERLAY_ARCH:-aarch64}" \
            TEMPIO_ARCH="${TEMPIO_ARCH:-aarch64}" \
            ;; \
        arm) \
            case "${TARGETVARIANT}" in \
                v7) \
                    S6_OVERLAY_ARCH="${S6_OVERLAY_ARCH:-arm}" \
                    TEMPIO_ARCH="${TEMPIO_ARCH:-armv7}" \
                    ;; \
                *) \
                    S6_OVERLAY_ARCH="${S6_OVERLAY_ARCH:-armhf}" \
                    TEMPIO_ARCH="${TEMPIO_ARCH:-armhf}" \
                    ;; \
            esac \
            ;; \
        386) \
            S6_OVERLAY_ARCH="${S6_OVERLAY_ARCH:-i686}" \
            TEMPIO_ARCH="${TEMPIO_ARCH:-i386}" \
            ;; \
    esac \
    && echo "Selected from TARGETARCH=${TARGETARCH} arch-specific" \
        " S6_OVERLAY_ARCH=${S6_OVERLAY_ARCH:=${TARGETARCH}}" \
        " TEMPIO_ARCH=${TEMPIO_ARCH:=${TARGETARCH}}" \
    && curl -L -f -s "https://github.com/${S6_OVERLAY_REPOSITORY}/releases/download/v${S6_OVERLAY_VERSION}/s6-overlay-${S6_OVERLAY_ARCH}.tar.xz" \
        | tar Jxvf - -C / \
    && curl -L -f -s -o /usr/bin/tempio \
        "https://github.com/${TEMPIO_REPOSITORY}/releases/download/${TEMPIO_VERSION}/tempio_${TEMPIO_ARCH}" \
    && chmod a+x /usr/bin/tempio

# Touch-ups and cleanup
RUN \
    mkdir -p /etc/fix-attrs.d \
    && mkdir -p /etc/services.d \
    && rm -rf /var/lib/apt/lists/*

#########################
# Final flattened image #
#########################

# Inherit config from the original base image
FROM ${BUILD_FROM}

# Copy everything from the merged build
COPY --from=merge / /

# S6-Overlay
ENTRYPOINT ["/init"]

# Set shell
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Default ENV
ENV \
    LANG="C.UTF-8" \
    DEBIAN_FRONTEND="noninteractive" \
    CURL_CA_BUNDLE="/etc/ssl/certs/ca-certificates.crt" \
    S6_BEHAVIOUR_IF_STAGE2_FAILS=2 \
    S6_CMD_WAIT_FOR_SERVICES_MAXTIME=0 \
    S6_CMD_WAIT_FOR_SERVICES=1 \
    S6_SERVICES_READYTIME=50

LABEL \
    io.hass.type="base" \
    io.hass.base.name="debian"
