# ML service container (phase 0)

Runs person 2's forecasting service ([AI-powered-healthcare-inventory-and-procurement](https://github.com/minaOstojic1000/AI-powered-healthcare-inventory-and-procurement), `src/ml`) next to the app. Their code is copied in **unchanged**.

## What runs

| Part | Where it comes from |
|---|---|
| ML code | Commit `e30ee0928a24c62a3e62b48844d9cea3aa7ae8cc`, `src/ml`, unchanged. |
| Model | `amazon/chronos-bolt-tiny` at revision `a0e552de83495b5c28c14c71c374f3e33280b340`, Apache License 2.0. The weights are baked into the image, with the model card and revision in `/licenses/chronos-bolt-tiny/`. |
| Dependencies | `requirements.txt` holds the direct pins. `requirements.lock.txt` holds all 47 packages, hash-pinned, with CPU-only PyTorch. |
| `serve.py` | Ours. It reads the model from the image and loads it at startup. `GET /ready` returns 200 once the model is loaded, and the healthcheck uses it. It also logs the time of each `/ml/*` call. |

In phase 0 the backend uses this service **only for forecasting**, with contract 1.0. The service has no `/ml/optimize` yet, so `ML_OPTIMIZE_CLIENT=mock` keeps optimization on the mock. The mock's recommendations stay marked SIMULATED. Forecasts from the model are not marked.

## Build and run

```powershell
python ml/vendor.py      # once: fetches and verifies the wheels, the model and the ML code into ml/vendor (~400 MB)
.\start.ps1 -WithML      # the whole app plus this service (runs vendor.py by itself if needed)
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
| Container start to `/ready` | 14 s, mostly importing PyTorch. Loading the model itself takes 0.14–0.16 s. |
| First forecast (cold) | 1.1 s (direct) / 0.25 s (from the backend) |
| Forecast, warm (90, 180 or 210 days of history, horizons 7/14/30) | 0.014–0.023 s |
| Full refresh of the demo data: 18 resource–location pairs, forecast + mock optimize | 2.6 s (first) / 1.8 s; forecasting pass 1.4 s / 1.0 s |
| Memory of the ML container | about 650 MB |

`ML_TIMEOUT_SECONDS=30` leaves a wide margin for contract 1.0, which needs one model call per forecast. Contract 2.0 adds calibration: about 31 model calls per forecast for a 4-day lead time and 180 days of history, per the ML side's estimate. At the warm speed measured here that is about 0.5–1 s per forecast, so 30 s should still be enough. It must be measured again once the 2.0 service exists.

Image size: about 2 GB, mostly CPU PyTorch.
