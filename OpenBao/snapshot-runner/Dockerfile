# OpenBao snapshot runner image.
#
# Pinned inputs (never mutable tags, never unpinned packages):
# - Base: python:3.12-alpine pinned by exact OCI index digest. The digest
#   resolves the same image content everywhere; look up a new one only when
#   deliberately upgrading (then re-record it here and in BUILD.md).
#     digest source: Docker Hub tag API, tag "3.12-alpine"
#     (currently the Python 3.12.16 series image; alpine Linux userland).
#
# No restic in the image: the runner's independent freshness probe was
# REMOVED by owner decision 2026-12-20 — backup alerting is zerobyte's own
# per-schedule failure/warning notifications (Discord destination id 1). The
# image is the digest-pinned base plus runner.py, nothing else.
FROM python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc

# Non-secret defaults only; every credential/value arrives via compose env /
# env_file (never baked into the image).
ENV BAO_ADDR=http://openbao:8200 \
    SNAPSHOTS_DIR=/snapshots \
    LISTEN_PORT=8080 \
    KEEP_LOCAL=3 \
    OPENBAO_METADATA_INVENTORY=disabled

WORKDIR /runner
COPY runner.py /runner/runner.py

CMD ["python3", "/runner/runner.py"]
