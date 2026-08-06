# syntax=docker/dockerfile:1.7
# Historical, superseded Debian development prototype. Current releases use
# Dockerfile.kali.local plus build-definition.json and image-policy.json v2.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}

ARG BASE_IMAGE
ARG DEBIAN_SNAPSHOT
ARG TOOL_LOCK_SHA256
ARG BINUTILS_VERSION
ARG CA_CERTIFICATES_VERSION
ARG FILE_VERSION
ARG NMAP_VERSION

LABEL io.xuanjipt.tool-image="true" \
      io.xuanjipt.task17-slice="supply-chain-v1" \
      io.xuanjipt.base-image="${BASE_IMAGE}" \
      io.xuanjipt.debian-snapshot="${DEBIAN_SNAPSHOT}" \
      io.xuanjipt.tool-lock-sha256="${TOOL_LOCK_SHA256}"

RUN printf '%s\n' \
        "deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}/ bookworm main" \
        "deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}/ bookworm-updates main" \
        "deb [check-valid-until=no] http://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}/ bookworm-security main" \
        > /etc/apt/sources.list \
    && rm -f /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Check-Valid-Until=false update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        binutils="${BINUTILS_VERSION}" \
        ca-certificates="${CA_CERTIFICATES_VERSION}" \
        file="${FILE_VERSION}" \
        nmap="${NMAP_VERSION}" \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /work \
    && chown 65532:65532 /work

COPY --chmod=0755 entrypoint.sh /usr/local/bin/xuanjipt-tool-entrypoint

WORKDIR /work
USER 65532:65532
ENTRYPOINT ["/usr/local/bin/xuanjipt-tool-entrypoint"]
CMD ["tail", "-f", "/dev/null"]
