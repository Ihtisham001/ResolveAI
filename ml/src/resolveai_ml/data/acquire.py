"""Download a pinned dataset, verify its checksum and record what it contains (P5-T1).

Usage (from ml/):
    uv run python -m resolveai_ml.data.acquire D1          # download (or reuse) and verify
    uv run python -m resolveai_ml.data.acquire D1 --pin    # first time only: record the checksum

A file is only ever moved into ml/data/raw/ after its sha256 matches the checksum committed in
ml/data/manifest.json. Without a recorded checksum the download is refused unless ``--pin`` is
given, which records it (review the change to manifest.json before committing it).
"""

import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from .sources import MANIFEST_PATH, RAW_DIR, SOURCES, Source, SourceFile
from .verify import measure

CHUNK = 1024 * 1024
TIMEOUT_SECONDS = 60
Opener = Callable[[str], IO[bytes]]


class AcquisitionError(Exception):
    pass


def _open_https(url: str) -> IO[bytes]:
    if not url.startswith("https://"):
        raise AcquisitionError(f"refusing a non-HTTPS URL: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "resolveai-ml-data/0.1"})  # noqa: S310 (https only, checked above)
    return urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS)  # noqa: S310


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, Any]:
    if not path.exists():
        return {"schema": 1, "datasets": {}}
    manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return manifest


def save_manifest(manifest: dict[str, Any], path: Path = MANIFEST_PATH) -> None:
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _download(file: SourceFile, target: Path, opener: Opener) -> tuple[str, int]:
    """Stream to a temporary file next to ``target``; return its sha256 and size."""
    if not file.url.startswith("https://"):
        raise AcquisitionError(f"refusing a non-HTTPS URL: {file.url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    digest, size = hashlib.sha256(), 0
    handle, temp_name = tempfile.mkstemp(dir=target.parent, prefix=".download-")
    try:
        with os.fdopen(handle, "wb") as out, opener(file.url) as response:
            for chunk in iter(lambda: response.read(CHUNK), b""):
                size += len(chunk)
                if size > file.max_bytes:
                    raise AcquisitionError(f"{file.name} is larger than {file.max_bytes} bytes")
                digest.update(chunk)
                out.write(chunk)
        os.replace(temp_name, target.with_suffix(target.suffix + ".unverified"))
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return digest.hexdigest(), size


def acquire(
    source: Source,
    *,
    pin: bool = False,
    opener: Opener = _open_https,
    raw_dir: Path = RAW_DIR,
    manifest_path: Path = MANIFEST_PATH,
    today: str | None = None,
) -> dict[str, Any]:
    """Make every file of ``source`` present and verified; return its manifest entry."""
    manifest = load_manifest(manifest_path)
    entry = manifest["datasets"].get(source.id, {})
    pinned = {f["name"]: f for f in entry.get("files", [])}
    files: list[dict[str, Any]] = []

    for file in source.files:
        target = raw_dir / source.id / file.name
        expected = pinned.get(file.name, {}).get("sha256")
        if expected is None and not pin:
            raise AcquisitionError(
                f"{source.id}/{file.name} has no recorded checksum: run once with --pin"
            )
        if target.exists() and expected is not None and sha256_of(target) == expected:
            files.append(pinned[file.name])
            continue

        digest, size = _download(file, target, opener)
        unverified = target.with_suffix(target.suffix + ".unverified")
        if expected is not None and digest != expected:
            unverified.unlink(missing_ok=True)
            raise AcquisitionError(
                f"{source.id}/{file.name}: sha256 {digest} does not match the recorded {expected}"
            )
        os.replace(unverified, target)
        record = pinned.get(file.name) or {}
        files.append(
            {**record, "name": file.name, "url": file.url, "bytes": size, "sha256": digest}
        )

    stats = {f["name"]: measure(raw_dir / source.id / f["name"], source) for f in files}
    new_entry = {
        "title": source.title,
        "homepage": source.homepage,
        "revision": source.revision,
        "licence": source.licence,
        "licence_url": source.licence_url,
        "retrieved_at": entry.get("retrieved_at")
        if entry.get("files") == files
        else (today or datetime.now(UTC).date().isoformat()),
        "files": files,
        "stats": stats,
    }
    manifest["datasets"][source.id] = new_entry
    save_manifest(manifest, manifest_path)
    return new_entry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("datasets", nargs="+", choices=sorted(SOURCES))
    parser.add_argument("--pin", action="store_true", help="record checksums not yet recorded")
    args = parser.parse_args(argv)
    for dataset in args.datasets:
        try:
            entry = acquire(SOURCES[dataset], pin=args.pin)
        except AcquisitionError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        for file in entry["files"]:
            stats = entry["stats"][file["name"]]
            rows = stats.get("rows", stats.get("conversations", len(stats.get("emotions", []))))
            print(f"{dataset} {file['name']}: {file['bytes']} bytes, {rows} records, verified")
            print(f"  sha256 {file['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
