"""Put the pinned forecasting model into the image (run by the Dockerfile).

    python fetch_model.py <offline dir> <target dir> <model id> <revision> <sha256 of model.safetensors>

Files found in <offline dir> (ml-service/vendor/model/chronos-bolt-tiny, filled by docker/vendor.py) are used as
they are; missing ones are downloaded from the Hugging Face Hub at the pinned revision. Either way the weights must
match the pinned SHA-256, or the build fails.
"""

import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

FILES = ("config.json", "model.safetensors", "README.md")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(offline: str, target: str, model_id: str, revision: str, expected: str) -> None:
    src, dst = Path(offline), Path(target)
    dst.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        if (src / name).is_file():
            shutil.copyfile(src / name, dst / name)
            print(f"{name}: from ml-service/vendor (offline)")
        else:
            url = f"https://huggingface.co/{model_id}/resolve/{revision}/{name}"
            with urllib.request.urlopen(url, timeout=300) as r, (dst / name).open("wb") as f:
                shutil.copyfileobj(r, f)
            print(f"{name}: downloaded from {url}")
    actual = sha256(dst / "model.safetensors")
    if actual != expected:
        raise SystemExit(f"model.safetensors SHA-256 {actual} does not match the pinned {expected}")
    (dst / "REVISION").write_text(f"{model_id}@{revision}\nmodel.safetensors sha256 {expected}\n")
    print(f"model {model_id}@{revision[:12]} verified")


if __name__ == "__main__":
    main(*sys.argv[1:6])
