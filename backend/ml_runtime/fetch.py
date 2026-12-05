"""Put the models named in models.lock.json into the local models directory, checked.

    python -m ml_runtime.fetch                       # download the release assets
    python -m ml_runtime.fetch --from-dir ../ml/artifacts   # or copy local training output

Every file is hashed before it is moved into place; a file that does not match the lock is
discarded. Files already present and matching are left alone. Standard library only.
"""

import argparse
import sys
import urllib.request
from pathlib import Path

from .artifacts import FILES, ModelSpec, default_models_dir, read_lock, sha256

TIMEOUT_S = 60


def _download(url: str) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(f"refusing a non-https URL: {url}")
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:  # noqa: S310 - https only
        data: bytes = response.read()
    return data


def fetch(spec: ModelSpec, dest: Path, from_dir: Path | None = None) -> list[str]:
    """Files written for one model (empty when it was already in place)."""
    written = []
    target = dest / spec.version
    for file in FILES:
        path = target / file
        if path.is_file() and sha256(path.read_bytes()) == spec.sha256[file]:
            continue
        if from_dir is None:
            data = _download(spec.url[file])
        else:
            data = (from_dir / spec.version / file).read_bytes()
        if sha256(data) != spec.sha256[file]:
            raise ValueError(f"{spec.version}/{file}: sha256 differs from models.lock.json")
        target.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(path.suffix + ".part")
        partial.write_bytes(data)
        partial.replace(path)
        written.append(f"{spec.version}/{file}")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ml_runtime.fetch")
    parser.add_argument("--dest", type=Path, default=None, help="default: $RESOLVEAI_MODELS_DIR")
    parser.add_argument("--from-dir", type=Path, default=None, help="copy from a local directory")
    args = parser.parse_args(argv)
    dest = args.dest or default_models_dir()
    try:
        for spec in read_lock():
            written = fetch(spec, dest, args.from_dir)
            print(f"{spec.task}: {spec.version} {'updated' if written else 'already in place'}")
    except (OSError, ValueError) as error:
        print(f"not fetched: {error}", file=sys.stderr)
        return 1
    print(f"models in {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
