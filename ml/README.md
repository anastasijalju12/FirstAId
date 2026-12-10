# ML service container (contract 2.0)

This container runs person 2's ML service next to the app: [AI-powered-healthcare-inventory-and-procurement](https://github.com/minaOstojic1000/AI-powered-healthcare-inventory-and-procurement), `src/ml`. It uses branch **`contract-v2`**, which we wrote on the backend side for person 2 to review; see `CHANGES_FOR_REVIEW.md` there.

## What runs

| Part | Where it comes from |
|---|---|
| ML code | Commit `e32cef2cde0048241b1bd9b343f5f94ca2c8b92c`, `src/ml`, branch `contract-v2` (based on their `main` at e30ee09). Until the branch is pushed, `vendor.py` fetches it from a local clone: set `ML_REPO_SOURCE=C:\dev\person2-ml`. |
| Model | `amazon/chronos-bolt-tiny` at revision `a0e552de83495b5c28c14c71c374f3e33280b340`, Apache License 2.0. The weights are baked into the image, with the model card and revision in `/licenses/chronos-bolt-tiny/`. |
| Dependencies | `requirements.txt` has the direct pins; their `requirements.txt` now has the same ones. `requirements.lock.txt` holds all 47 packages, hash-pinned, with CPU-only PyTorch. |
| `serve.py` | Ours. It logs the time of each `/ml/*` call. The branch loads the model at startup and serves `GET /ready` itself; `serve.py` adds both only for older commits. |

The backend uses this service with **contract 2.0** for both calls (`ML_SCHEMA_VERSION=2.0`, `ML_OPTIMIZE_CLIENT=same`):

- `/ml/forecast` returns the calibrated daily forecast, with the safety stock and reorder point.
- `/ml/optimize` is their decision engine. Purchases come without a supplier, and transfers name their batches.

Nothing is marked SIMULATED. Resource/location pairs without a complete planning policy get a forecast but no plan (an empty plan with a warning). This is the default setup of the app (`docker-compose.yml`). The earlier phase 0 setup still works: set `ML_SCHEMA_VERSION=1.0` and `ML_OPTIMIZE_CLIENT=mock` in `.env`.

## Build and run

```powershell
$env:ML_REPO_SOURCE = "C:\dev\person2-ml"   # only until branch contract-v2 is pushed
python ml/vendor.py      # once: fetches and verifies the wheels, the model and the ML code into ml/vendor (~400 MB)
.\start.ps1             # the whole app with this service (runs vendor.py by itself if needed)
```

The image build needs **no network**. `python vendor.py` fetches and checks every input on the host:

- the wheel hashes;
- the model file's SHA-256, as recorded by the Hub for the pinned revision;
- the commit.

This was verified with `docker build --network=none -t firstaid-ml ml`.

The build is offline on purpose. On this machine the antivirus inspects HTTPS traffic from containers (Avast Web Shield). Containers do not trust its certificate, so any `pip install` or `git clone` inside a build fails. The host trusts it, so downloading on the host works.

To change a dependency, edit `requirements.txt`, then run `python vendor.py --lock`. This needs `uv`, which resolves the dependencies for Linux rather than for this Windows host. Then rebuild.

## Measured (10.12.2026, Windows 10 host, Docker Desktop, CPU only, `OMP_NUM_THREADS=2`)

| What | Time |
|---|---|
| Container start to `/ready` | about 14 s, mostly importing PyTorch. Loading the model itself takes 0.15 s. |
| Forecast 2.0 with a planning policy (calibration: 30 backtests plus the forecast, about 31 model calls) | 0.30–0.52 s |
| Forecast 2.0 without a policy (one model call) | 0.015–0.02 s |
| Optimize 2.0 (decision engine) | 0.001–0.012 s |
| Full morning run on the owner's data: 18 pairs, 3 with a complete policy, forecast and optimize | 5.3 s on a fresh container / 3.8–3.9 s after; forecasting pass 3.2 s / 2.2 s |
| Memory of the ML container | about 340 MB after the runs |
| Phase 0 for comparison: 18 pairs, contract 1.0, mock optimize | 2.6 s / 1.8 s |

`ML_TIMEOUT_SECONDS=30` stays. The slowest call, a calibrated forecast, takes about 0.5 s, so 30 s leaves a large margin even on a slower machine. With a policy on all 18 pairs, the forecasting pass would take about 18 × 0.5 s = 9 s.

Image size: about 2 GB, mostly CPU PyTorch.
