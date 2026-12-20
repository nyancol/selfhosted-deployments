# snapshot-runner image: build, pinning and verification

The runner ships as a locally built image. The final `compose.yaml` references
it **by exact digest** (immutable content address) — never by a mutable tag.
This file is the reproducible build and verification procedure, plus the
release-note brief for the pinned versions.

## Pinned inputs (as committed)

| Input | Value | Source |
| --- | --- | --- |
| Base image | `python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc` | Docker Hub tag API for `3.12-alpine` (OCI index digest; currently the Python 3.12.16 image) |
| restic | `v0.20.0` (upstream release, 2026-11-19), `linux_amd64` release binary | restic GitHub releases |
| restic SHA256SUMS asset | `sha256:57850f4ec5257e288388f708c9866eea83f9d8a91f103f48408be63af1a709f3` | same release; independently downloaded and hashed (matches the GitHub API asset digest) |
| restic linux_amd64.bz2 | `0ccd9fa7885074a24603b051e01bf9bd8b5e45d6a1791e9d9887e9e9372107f7` (as recorded in that SHA256SUMS) | verified inside the Docker build (`sha256sum -c`) |

The Docker build **fails closed** on any checksum mismatch: it first verifies
the downloaded `SHA256SUMS` against the pinned digest, then verifies the
downloaded `restic_0.20.0_linux_amd64.bz2` against that SHA256SUMS, and prints
`restic version` before installing. No package manager or mutable tag is
involved for restic.

## Build (reference build performed 2026-12-20)

```bash
cd OpenBao/snapshot-runner
docker build -t openbao-snapshot-runner .
docker images --no-trunc --format '{{.ID}}' openbao-snapshot-runner
# reference build on this machine produced:
#   sha256:e781a212e5c7ddfd1227ed1c91b0b67e762332f66d8d52e823e794e2dfd0cf42
```

Verified during the reference build: `SHA256SUMS: OK`,
`restic_0.20.0_linux_amd64.bz2: OK`,
`restic 0.20.0 compiled with go1.27.4 on linux/amd64`,
`Python 3.12.16` inside the image, and a container smoke test
(`GET /health` → 200 `{"status":"ok"}`; unauthenticated `POST /snapshot` →
fail-closed 5xx; unknown route → 404).

## Reproducibility and verification procedure (homelab host)

The build is **input-reproducible** and **content-verifiable**, but not
bit-identical across rebuilds: plain `docker build` stamps layer creation
times, so two builds of the same Dockerfile produce different final image IDs
(the base-image layers and the download layer stay byte-identical — verified:
the first five `RootFS` diff_ids match across rebuilds — while the
mtime-carrying final layers differ). Therefore:

1. **Build once on the homelab host** from the synced tree (same Dockerfile,
   same pinned base digest, same restic args). The build aborts on any
   checksum mismatch, so a successful build proves the pinned inputs.
2. **Record the digest** and pin it in `OpenBao/compose.yaml`:
   `image: openbao-snapshot-runner@sha256:<digest>` (one-line change; update
   the reference in this file too). This repo carries the digest of the
   reference build above as the starting value.
3. **Verify the built image**:
   - `docker run --rm openbao-snapshot-runner@sha256:<digest> restic version`
     → `restic 0.20.0 …` (matches the pinned release);
   - build log shows `SHA256SUMS: OK` and `restic_0.20.0_linux_amd64.bz2: OK`;
   - `docker inspect --format '{{json .RootFS}}' openbao-snapshot-runner` —
     the base layers must match the reference build
     (`sha256:192ef72f…,sha256:598e4d69…,sha256:1b1599dc…,sha256:cb655d92…,sha256:83e1451c…`
     for `python:3.12-alpine@sha256:3ed2b2d6…` + the wget layer);
   - `docker run --rm openbao-snapshot-runner@sha256:<digest> python3 --version`
     → `Python 3.12.16`.
4. **Bit-identical alternative:** to transport one exact build instead of
   rebuilding, `docker save openbao-snapshot-runner | ssh host docker load` —
   loading preserves the image ID, so the digest in compose keeps matching.

Docker resolves `name@sha256:<image-id>` against the local image store (the
image id is the content digest of the image config), so a locally built image
referenced this way runs without any registry; if the image is absent,
compose fails loudly instead of silently substituting another image.

## Release-note brief (selected versions)

**python:3.12-alpine (Python 3.12.16 series, Alpine Linux userland).** The
3.12 line is in security-fix-only maintenance (source-dist support phase ended
2025-04; final EOL 2028-10). Latest patch is 3.12.16 (2026-10-25); the pinned
digest locks exactly the image content the tag resolved to at pin time
(2026-12-16 push). No known breaking changes relevant to this stdlib-only
runner; the image deliberately carries no pip packages. Security maintenance
continues for 3.12 until 2028-10 — an upgrade to a newer minor (3.13/3.14) is
possible later but is a deliberate, digest-changing bump.

**restic 0.20.0 (2026-11-19) — most relevant changes:**

- **Security:** `restore --ownership-by-name` no longer falls back to
  UID/GID 0 for unresolvable names (a combined setuid/setgid restore risk,
  #22178); `restore` now rejects trees with duplicate/out-of-order node names
  that could write through a symlink outside the restore target (#22180).
  Neither affects the runner's read-only `restic snapshots` probe, but both
  make future restores of the repo safer.
- Bugfixes: no crash on truncated key/config files; empty repository location
  files rejected instead of silently targeting the current directory; swift
  backend password redacted from debug logs.
- Enhancement: reduced in-memory index memory; JSON output for `prune`.
- Toolchain: built with Go 1.26.10 (only relevant for source builds — we use
  the released binary, checksum-verified).

No migration steps: this is a fresh component; the restic repository is
created later by zerobyte's provisioning apply (owner-approved step).
