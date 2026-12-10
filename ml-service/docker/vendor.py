"""Optional: fetch the ML image's inputs into ml-service/vendor/, so the image builds with no network access.

    python ml-service/docker/vendor.py            # wheels (from requirements.lock.txt) and the model weights
    python ml-service/docker/vendor.py --lock     # re-resolve requirements.txt into requirements.lock.txt first

Without it the Docker build downloads the same pinned inputs itself. Use it where HTTPS is intercepted for
containers (e.g. antivirus TLS scanning): the downloads then happen here, on the host, with the host's trust store,
and are checked the same way (wheel hashes, the model file's SHA-256). Run it with Python 3.10+ on the host.

Everything goes to ml-service/vendor/ (git-ignored, about 320 MB).
"""

import argparse
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE.parent / "vendor"

MODEL_ID = "amazon/chronos-bolt-tiny"
MODEL_REVISION = "a0e552de83495b5c28c14c71c374f3e33280b340"
MODEL_FILES = ("config.json", "model.safetensors", "README.md")

# Target platform of the image (python:3.12-slim, x86_64).
PLATFORM = ["--only-binary=:all:", "--python-version", "3.12", "--implementation", "cp", "--abi", "cp312"] + [
    a for p in ("manylinux_2_28_x86_64", "manylinux_2_17_x86_64", "manylinux2014_x86_64", "linux_x86_64")
    for a in ("--platform", p)
]
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"


def pip(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", *args], check=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def lock() -> None:
    """Resolve requirements.txt for the image's platform (Linux x86_64, CPython 3.12) into requirements.lock.txt
    with hashes. Uses uv (`pip install uv`), which evaluates environment markers for the target platform rather
    than for this host (pip's resolver would miss Linux-only dependencies such as hf-xet)."""
    uv = os.environ.get("UV") or shutil.which("uv")
    if uv is None:
        raise SystemExit("--lock needs uv on PATH: pip install uv")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "lock.txt"
        subprocess.run([uv, "pip", "compile", str(HERE / "requirements.txt"), "--python-platform",
                        "x86_64-manylinux_2_28", "--python-version", "3.12", "--generate-hashes", "--native-tls",
                        "--index-strategy", "unsafe-best-match", "--no-header", "--quiet", "-o", str(out)], check=True)
        header = [
            "# Full, hash-pinned dependency set of the ML image (Linux x86_64, CPython 3.12), resolved from",
            "# requirements.txt by `python vendor.py --lock`. The image installs exactly these wheels, offline.",
            f"--extra-index-url {TORCH_INDEX}",
        ]
        text = "\n".join(header) + "\n" + out.read_text(encoding="utf-8")
        (HERE / "requirements.lock.txt").write_text(text, encoding="utf-8", newline="\n")
    print("requirements.lock.txt written")


def wheels() -> None:
    target = VENDOR / "wheels"
    target.mkdir(parents=True, exist_ok=True)
    pip("download", "--no-deps", "--require-hashes", "--quiet", *PLATFORM, "-d", str(target),
        "-r", str(HERE / "requirements.lock.txt"))
    print(f"wheels: {len(list(target.glob('*.whl')))} in {target}")


def model_sha256() -> str:
    """The SHA-256 that the Hub records for model.safetensors at the pinned revision (Git LFS pointer)."""
    url = f"https://huggingface.co/api/models/{MODEL_ID}/revision/{MODEL_REVISION}?blobs=true"
    with urllib.request.urlopen(url, context=ssl.create_default_context(), timeout=60) as r:
        info = json.load(r)
    [sibling] = [s for s in info["siblings"] if s["rfilename"] == "model.safetensors"]
    return sibling["lfs"]["sha256"]


def model() -> None:
    target = VENDOR / "model" / "chronos-bolt-tiny"
    target.mkdir(parents=True, exist_ok=True)
    ctx = ssl.create_default_context()
    for name in MODEL_FILES:
        dest = target / name
        if not dest.exists():
            url = f"https://huggingface.co/{MODEL_ID}/resolve/{MODEL_REVISION}/{name}"
            with urllib.request.urlopen(url, context=ctx, timeout=300) as r, dest.open("wb") as f:
                shutil.copyfileobj(r, f)
    expected = model_sha256()
    if sha256(target / "model.safetensors") != expected:
        (target / "model.safetensors").unlink()
        raise SystemExit("model.safetensors does not match the pinned revision's SHA-256; removed, run again")
    (target / "REVISION").write_text(f"{MODEL_ID}@{MODEL_REVISION}\nmodel.safetensors sha256 {expected}\n")
    print(f"model: {MODEL_ID}@{MODEL_REVISION[:12]} verified in {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock", action="store_true", help="re-resolve requirements.txt first")
    args = parser.parse_args()
    if args.lock:
        lock()
    wheels()
    model()


if __name__ == "__main__":
    main()
