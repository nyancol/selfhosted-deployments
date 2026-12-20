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

## Build (reference build performed 2026-12-20, post-review rebuild)

```bash
cd OpenBao/snapshot-runner
docker build -t openbao-snapshot-runner .
docker images --no-trunc --format '{{.ID}}' openbao-snapshot-runner
# reference build after the failure-boundary-fix rebuild produced:
#   sha256:1056b9c6db3b46fbd219f05389f7307d51468f7f5dbed2eca52756f1a737b45f
```

Verified during the reference build(s): `SHA256SUMS: OK`,
`restic_0.20.0_linux_amd64.bz2: OK`,
`restic 0.20.0 compiled with go1.27.4 on linux/amd64`,
`Python 3.12.16` inside the image, and container smoke tests
(`GET /health` → 200 `{"status":"ok"}`; unauthenticated `POST /snapshot` →
fail-closed 5xx; unknown route → 404; the compose healthcheck command exits 0
against the running container).

## Reproducibility and verification procedure (homelab host)

The build is **input-reproducible** and **content-verifiable**, but not
bit-identical across rebuilds: plain `docker build` stamps layer creation
times, so two builds of the same Dockerfile produce different final image IDs
(the pinned base image's layers are byte-identical every time — verified, see
the diff_ids below — while the mtime-carrying final layers differ).
Therefore:

1. **Build once on the homelab host** from the synced tree (same Dockerfile,
   same pinned base digest, same restic args). The build aborts on any
   checksum mismatch, so a successful build proves the pinned inputs.
2. **Record the digest** and pin it in `OpenBao/compose.yaml`:
   `image: openbao-snapshot-runner@sha256:<digest>` (one-line change; update
   the reference in this file too). This repo carries the digest of the
   reference build above as the starting value.
3. **Verify the built image**:
   - `docker run --rm openbao-snapshot-runner@sha256:<digest> restic version`
     → `restic 0.20.0 compiled with go1.27.4 on linux/amd64` (matches the
     pinned release);
   - build log shows `SHA256SUMS: OK` and `restic_0.20.0_linux_amd64.bz2: OK`;
   - `docker inspect --format '{{json .RootFS}}' openbao-snapshot-runner` —
     the pinned base image's layers must appear first and byte-identical:
     `sha256:192ef72f2d77ba1ab2ecf129e48326122398b53a3b67f8b5301e97c807a02eb3`,
     `sha256:598e4d69afe217021cc623ba2b2a4387525952b9f43b77941546ee1a61928656`,
     `sha256:1b1599dc694f277dd6152b33eb79ae86f5c2ac39336134d3a82cb7f4ab110a7e`,
     `sha256:cb655d920ea195efa3cc78c11c5340f60b3c3f282d001a1ac35a8f1ee37b877f`,
     `sha256:83e1451c2b5e3305fbaf90fe36d4d2768dd285c619e6add7c4cbc8576cc41a0a`
     (these five diff_ids belong to `python:3.12-alpine@sha256:3ed2b2d6…` and
     are identical across every build from that base; the remaining layers
     carry build-time mtimes and legitimately differ between rebuilds);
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
- Toolchain: the released linux_amd64 binary is compiled with **Go 1.27.4**
  (verified in the built image); the 0.20.0 changelog requires Go 1.26.10+
  only for building restic from source — irrelevant here since we use the
  checksum-verified release binary.

No migration steps: this is a fresh component; the restic repository is
created later by zerobyte's provisioning apply (owner-approved step).
