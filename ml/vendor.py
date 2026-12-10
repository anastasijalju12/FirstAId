"""Fetch everything the ML image needs into ml/vendor/, so the image builds with no network access.

    python ml/vendor.py            # wheels (from requirements.lock.txt), model weights, ML source code
    python ml/vendor.py --lock     # re-resolve requirements.txt into requirements.lock.txt first

Why: the Docker build then needs no network at all (verified with `docker build --network=none`), every input is
pinned and checked (wheel hashes, the model file's SHA-256, the ML repository commit), and the build also works
where HTTPS is intercepted for containers (e.g. antivirus TLS scanning), because downloads happen here, on the
host, with the host's trust store. Run it with Python 3.10+ on the host; it needs git.

Everything goes to ml/vendor/ (git-ignored, about 400 MB).
"""

import argparse
import hashlib
import io
import json
import os
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor"

ML_REPO = "https://github.com/minaOstojic1000/AI-powered-healthcare-inventory-and-procurement.git"
# Branch contract-v2 (contract 2.0, made on the backend side for person 2's review; see its CHANGES_FOR_REVIEW.md).
# Until that branch is pushed, set ML_REPO_SOURCE to a local clone that has the commit (e.g. C:\dev\person2-ml).
ML_COMMIT = "e32cef2cde0048241b1bd9b343f5f94ca2c8b92c"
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


def source() -> None:
    """Person 2's src/ml at the pinned commit (git archive: tracked files only, nothing else)."""
    cache = VENDOR / "ml-repo.git"
    if not cache.exists():
        subprocess.run(["git", "clone", "--bare", "--filter=blob:none", ML_REPO, str(cache)], check=True)
    def have() -> bool:
        return subprocess.run(["git", "-C", str(cache), "cat-file", "-e", f"{ML_COMMIT}^{{commit}}"],
                              capture_output=True).returncode == 0

    local = os.environ.get("ML_REPO_SOURCE")
    if not have() and local:
        subprocess.run(["git", "-C", str(cache), "fetch", local, "+refs/heads/*:refs/remotes/local/*"], check=True)
    if not have():
        subprocess.run(["git", "-C", str(cache), "fetch", "origin", ML_COMMIT], check=True)
    archive = subprocess.run(["git", "-C", str(cache), "archive", "--format=tar", ML_COMMIT, "src/ml"],
                             check=True, capture_output=True).stdout
    target = VENDOR / "ml-src"
    shutil.rmtree(target, ignore_errors=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(target, filter="data")
    (target / "PINNED_COMMIT").write_text(f"{ML_REPO}@{ML_COMMIT}\n")
    print(f"source: {ML_COMMIT[:12]} in {target / 'src' / 'ml'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock", action="store_true", help="re-resolve requirements.txt first")
    args = parser.parse_args()
    if args.lock:
        lock()
    wheels()
    model()
    source()


if __name__ == "__main__":
    main()
