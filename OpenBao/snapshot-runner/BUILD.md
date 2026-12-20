# snapshot-runner image: build, pinning and verification

The runner ships as a locally built image. The final `compose.yaml` references
it **by exact digest** (immutable content address) — never by a mutable tag.
This file is the reproducible build and verification procedure, plus the
release-note brief for the pinned base.

## Pinned inputs (as committed)

| Input | Value | Source |
| --- | --- | --- |
| Base image | `python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc` | Docker Hub tag API for `3.12-alpine` (OCI index digest; currently the Python 3.12.16 image) |

There is **no restic in the image**: the runner's independent freshness probe
was REMOVED by owner decision 2026-12-20 — backup alerting is zerobyte's own
per-schedule failure/warning notifications through the existing healthy
Discord destination id 1 (start/success silent). The image is the
digest-pinned base plus `runner.py`, nothing else; no package manager and no
external binary download is involved in the build.

## Build (reference build performed 2026-12-20, post probe-removal)

```bash
cd OpenBao/snapshot-runner
docker build -t openbao-snapshot-runner .
docker images --no-trunc --format '{{.ID}}' openbao-snapshot-runner
# reference build after the freshness-probe removal produced:
#   sha256:418db9cefcf4e499c461a299d8ea5a70f7b3776fa74f4b96f8b67b112061a771
```

Verified for the reference build: `Python 3.12.16` inside the image; `restic`
absent (`command -v restic` finds nothing); container smoke tests —
`GET /health` → 200 `{"status":"ok"}`, unauthenticated `POST /snapshot` →
401, wrong bearer → 403 (with a dummy webhook secret configured), unknown
route → 404, wrong method → 405, and the compose healthcheck command exits 0
against the running container.

## Reproducibility and verification procedure (homelab host)

The build is **input-reproducible** and **content-verifiable**, but not
bit-identical across rebuilds: plain `docker build` stamps layer creation
times, so two builds of the same Dockerfile produce different final image IDs
(the pinned base image's layers are byte-identical every time — verified, see
the diff_ids below — while the mtime-carrying final layers differ).
Therefore:

1. **Build once on the homelab host** from the synced tree (same Dockerfile,
   same pinned base digest). No downloads are involved, so there is nothing
   to checksum inside the build — the only pinned content is the base image.
2. **Record the digest** and pin it in `OpenBao/compose.yaml`:
   `image: openbao-snapshot-runner@sha256:<digest>` (one-line change; update
   the reference in this file too). This repo carries the digest of the
   reference build above as the starting value.
3. **Verify the built image**:
   - `docker run --rm openbao-snapshot-runner@sha256:<digest> python3 --version`
     → `Python 3.12.16`;
   - `docker run --rm openbao-snapshot-runner@sha256:<digest> sh -c
     "command -v restic || echo NO-RESTIC"` → `NO-RESTIC` (probe removed);
   - `docker inspect --format '{{json .RootFS}}' openbao-snapshot-runner` —
     the pinned base image's layers must appear first and byte-identical:
     `sha256:192ef72f2d77ba1ab2ecf129e48326122398b53a3b67f8b5301e97c807a02eb3`,
     `sha256:598e4d69afe217021cc623ba2b2a4387525952b9f43b77941546ee1a61928656`,
     `sha256:1b1599dc694f277dd6152b33eb79ae86f5c2ac39336134d3a82cb7f4ab110a7e`,
     `sha256:cb655d920ea195efa3cc78c11c5340f60b3c3f282d001a1ac35a8f1ee37b877f`
     (these four diff_ids are exactly the layers of
     `python:3.12-alpine@sha256:3ed2b2d6…`; the remaining layers carry
     build-time mtimes and legitimately differ between rebuilds);
   - the smoke checks listed above (health / 401 / 403 / 404 / 405 and the
     healthcheck command).
4. **Bit-identical alternative:** to transport one exact build instead of
   rebuilding, `docker save openbao-snapshot-runner | ssh host docker load` —
   loading preserves the image ID, so the digest in compose keeps matching.

Docker resolves `name@sha256:<image-id>` against the local image store (the
image id is the content digest of the image config), so a locally built image
referenced this way runs without any registry; if the image is absent,
compose fails loudly instead of silently substituting another image.

## Release-note brief (selected version)

**python:3.12-alpine (Python 3.12.16 series, Alpine Linux userland).** The
3.12 line is in security-fix-only maintenance (source-dist support phase ended
2025-04; final EOL 2028-10). Latest patch is 3.12.16 (2026-10-25); the pinned
digest locks exactly the image content the tag resolved to at pin time
(2026-12-16 push). No known breaking changes relevant to this stdlib-only
runner; the image deliberately carries no pip packages. Security maintenance
continues for 3.12 until 2028-10 — an upgrade to a newer minor (3.13/3.14) is
possible later but is a deliberate, digest-changing bump.

(Previous brief entries for restic were removed together with the probe: the
runner image no longer contains restic, and backup alerting relies on
zerobyte's own notifications.)
