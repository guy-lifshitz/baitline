#!/usr/bin/env python3
"""Fetch the official Cairn worker image BY DIGEST from ghcr.io into an OCI image layout directory
(stdlib only, anonymous pull), verifying the SHA-256 of every blob. An alternative to `docker pull` when the build
host has little free disk (the image is ~7 GB compressed). Load it into the lab VM's Docker with:
    tar -C <dir> -cf - . | docker load
Usage: python3 -I fetch-worker-image.py <out-dir> [--attestation-only]
"""
import hashlib
import json
import os
import sys
import urllib.request

REPO = "oritera/cairn-worker-container"
INDEX = "sha256:d90d40b7c634b8d5dc9464e04b863a185b9efe964ffd2b246f6e5cbc2a2ef053"      # :latest on 2026-12-08
MANIFEST = "sha256:d41bd6922951e7237f0c1c2cd4451b4bb7d38cf373e2258ae00b841a71fcdfc2"   # linux/amd64 (the only platform)
ATTEST = "sha256:7c35da24df9b63b6c5d26c0e8f3bbc8551a2ebd3b84fcd3c28a5168ddc3bf4e3"     # buildkit attestation manifest
TAG = "arena/cairn-worker:d41bd69"
ACCEPT = ", ".join(["application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
                    "application/vnd.docker.distribution.manifest.v2+json",
                    "application/vnd.docker.distribution.manifest.list.v2+json"])


def token():
    u = f"https://ghcr.io/token?scope=repository:{REPO}:pull"
    for attempt in range(5):
        try:
            return json.load(urllib.request.urlopen(u, timeout=60))["token"]
        except OSError as e:
            if attempt == 4:
                raise
            print("retry token", e, flush=True)


def get(path, tok, accept=None):
    for attempt in range(5):  # retry: the registry token endpoint times out now and then
        try:
            r = urllib.request.Request(f"https://ghcr.io/v2/{REPO}/{path}", headers={"Authorization": f"Bearer {tok}"})
            if accept:
                r.add_header("Accept", accept)
            return urllib.request.urlopen(r, timeout=300)
        except OSError as e:
            if attempt == 4:
                raise
            print("retry", path[:40], e, flush=True)


def blob_path(out, digest):
    return os.path.join(out, "blobs", "sha256", digest.split(":", 1)[1])


def save_verified(out, digest, resp):
    p = blob_path(out, digest)
    if os.path.exists(p):
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for c in iter(lambda: f.read(1 << 20), b""):
                h.update(c)
        if "sha256:" + h.hexdigest() == digest:
            resp.close()
            return p
    h, tmp = hashlib.sha256(), p + ".part"
    with open(tmp, "wb") as f:
        for c in iter(lambda: resp.read(1 << 20), b""):
            h.update(c)
            f.write(c)
    if "sha256:" + h.hexdigest() != digest:
        os.unlink(tmp)
        raise SystemExit(f"digest mismatch for {digest}")
    os.rename(tmp, p)
    return p


def fetch_blob(out, b):
    """Resumable download of one layer/config blob (HTTP Range), then SHA-256 check. Truncated streams resume."""
    digest, size = b["digest"], b["size"]
    p, tmp = blob_path(out, digest), blob_path(out, digest) + ".part"
    if os.path.exists(p):
        return save_verified(out, digest, io_empty())
    for attempt in range(200):
        have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
        if have >= size:
            break
        try:
            r = urllib.request.Request(f"https://ghcr.io/v2/{REPO}/blobs/{digest}",
                                       headers={"Authorization": f"Bearer {token()}", "Range": f"bytes={have}-"})
            resp = urllib.request.urlopen(r, timeout=120)
            if have and resp.status != 206:
                have = 0  # server ignored Range: restart
            with open(tmp, "ab" if have else "wb") as f:
                for c in iter(lambda: resp.read(1 << 20), b""):
                    f.write(c)
        except OSError as e:
            print("resume", digest[:19], have, e, flush=True)
    h = hashlib.sha256()
    with open(tmp, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    if "sha256:" + h.hexdigest() != digest:
        os.unlink(tmp)
        raise SystemExit(f"digest mismatch for {digest}")
    os.rename(tmp, p)
    return p


class io_empty:
    def read(self, n=-1):
        return b""

    def close(self):
        pass


def main():
    out = sys.argv[1]
    os.makedirs(os.path.join(out, "blobs", "sha256"), exist_ok=True)
    tok = token()
    # index -> must list MANIFEST as linux/amd64
    idx = json.load(open(save_verified(out, INDEX, get(f"manifests/{INDEX}", tok, ACCEPT))))
    assert any(m["digest"] == MANIFEST and m.get("platform", {}).get("architecture") == "amd64" for m in idx["manifests"])
    att = json.load(open(save_verified(out, ATTEST, get(f"manifests/{ATTEST}", tok, ACCEPT))))
    for l in att.get("layers", []):  # provenance / sbom statements (small)
        save_verified(out, l["digest"], get(f"blobs/{l['digest']}", tok))
        print("attestation layer", l.get("annotations", {}).get("in-toto.io/predicate-type"), l["digest"][:19], flush=True)
    if "--attestation-only" in sys.argv:
        return
    man = json.load(open(save_verified(out, MANIFEST, get(f"manifests/{MANIFEST}", tok, ACCEPT))))
    blobs = [man["config"]] + man["layers"]
    total = sum(b["size"] for b in blobs)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as ex:  # parallel blobs; each one resumable
        for b, _ in zip(blobs, ex.map(lambda b: fetch_blob(out, b), blobs)):
            print(f"ok {b['digest'][:19]} {b['size'] / 1e9:.2f} GB (total {total / 1e9:.2f} GB)", flush=True)
    with open(os.path.join(out, "oci-layout"), "w") as f:
        json.dump({"imageLayoutVersion": "1.0.0"}, f)
    with open(os.path.join(out, "index.json"), "w") as f:
        json.dump({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json", "manifests": [{
            "mediaType": man.get("mediaType", "application/vnd.oci.image.manifest.v1+json"), "digest": MANIFEST,
            "size": os.path.getsize(blob_path(out, MANIFEST)), "platform": {"architecture": "amd64", "os": "linux"},
            "annotations": {"io.containerd.image.name": f"docker.io/{TAG}", "org.opencontainers.image.ref.name": TAG}}]}, f)
    print("done", out, flush=True)


if __name__ == "__main__":
    main()
