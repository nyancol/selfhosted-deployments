# OpenBao snapshot runner image.
#
# Pinned inputs (never mutable tags, never unpinned packages):
# - Base: python:3.12-alpine pinned by exact OCI index digest. The digest
#   resolves the same image content everywhere; look up a new one only when
#   deliberately upgrading (then re-record it here and in BUILD.md).
#     digest source: Docker Hub tag API, tag "3.12-alpine"
#     (currently the Python 3.12.16 series image; alpine Linux userland).
# - restic: exact upstream release v0.20.0, linux_amd64 release binary,
#   verified two ways inside this build:
#     1. the downloaded SHA256SUMS must itself match the pinned SHA256 below
#        (asset digest, from the GitHub release API + independently computed),
#     2. the downloaded linux_amd64.bz2 must match the SHA256SUMS entry.
#   Any mismatch aborts the build.
FROM python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc

ARG RESTIC_VERSION=0.20.0
# sha256 of the upstream SHA256SUMS asset itself
# (https://github.com/restic/restic/releases/download/v0.20.0/SHA256SUMS).
ARG RESTIC_SHA256SUMS_SHA256=57850f4ec5257e288388f708c9866eea83f9d8a91f103f48408be63af1a709f3

RUN set -eu; \
    cd /tmp; \
    wget -q "https://github.com/restic/restic/releases/download/v${RESTIC_VERSION}/restic_${RESTIC_VERSION}_linux_amd64.bz2"; \
    wget -q -O SHA256SUMS \
      "https://github.com/restic/restic/releases/download/v${RESTIC_VERSION}/SHA256SUMS"; \
    echo "${RESTIC_SHA256SUMS_SHA256}  SHA256SUMS" | sha256sum -c -; \
    grep "restic_${RESTIC_VERSION}_linux_amd64.bz2" SHA256SUMS | sha256sum -c -; \
    python3 -c "import bz2; open('/tmp/restic','wb').write(bz2.decompress(open('/tmp/restic_${RESTIC_VERSION}_linux_amd64.bz2','rb').read()))"; \
    chmod 0755 /tmp/restic; \
    /tmp/restic version; \
    mv /tmp/restic /usr/local/bin/restic; \
    rm -f "/tmp/restic_${RESTIC_VERSION}_linux_amd64.bz2" /tmp/SHA256SUMS; \
    restic version

# Non-secret defaults only; every credential/value arrives via compose env /
# env_file (never baked into the image).
ENV BAO_ADDR=http://openbao:8200 \
    SNAPSHOTS_DIR=/snapshots \
    LISTEN_PORT=8080 \
    KEEP_LOCAL=3 \
    OPENBAO_METADATA_INVENTORY=disabled \
    FRESHNESS_CHECK_MINUTES=60 \
    STALE_AFTER_HOURS=26 \
    REPEAT_ALERT_HOURS=6

WORKDIR /runner
COPY runner.py /runner/runner.py

CMD ["python3", "/runner/runner.py"]
