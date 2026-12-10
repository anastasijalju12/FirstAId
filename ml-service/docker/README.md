# ML service container (contract 2.0)

`ml-service/` holds person 2's ML service: the forecasting model, the adaptive safety stock and the decision engine, in `src/ml`. Where it came from is in [UPSTREAM.md](../UPSTREAM.md). Their own README is [../README.md](../README.md). From now on the code is changed here, in FirstAId.

This folder (`docker/`) and `../Dockerfile` are ours. They run that code as the `ml` container of `docker-compose.yml`.

## What runs

| Part | Where it comes from |
|---|---|
| ML code | `ml-service/src/ml` (copied from branch `contract-v2`, commit `e32cef2`; see UPSTREAM.md). |
| Model | `amazon/chronos-bolt-tiny` at revision `a0e552de83495b5c28c14c71c374f3e33280b340`, Apache License 2.0. The weights are baked into the image, checked against the pinned SHA-256, with the model card and revision in `/licenses/chronos-bolt-tiny/`. |
| Dependencies | `requirements.txt` has the direct pins (the same as `src/ml/requirements.txt`, without the test tools). `requirements.lock.txt` holds all 47 packages, hash-pinned, with CPU-only PyTorch. |
| `serve.py` | Container entry point. It logs the time of each `/ml/*` call. The code loads the model at startup and serves `GET /ready` itself; `serve.py` adds both only as a fallback. |
| `fetch_model.py` | Puts the model into the image during the build, from `ml-service/vendor` if it is there, otherwise from the Hugging Face Hub. Either way it checks the SHA-256. |

The backend uses this service with **contract 2.0** for both calls (`ML_SCHEMA_VERSION=2.0`, `ML_OPTIMIZE_CLIENT=same`):

- `/ml/forecast` returns the calibrated daily forecast, with the safety stock and reorder point.
- `/ml/optimize` is their decision engine. Purchases come without a supplier, and transfers name their batches.

Nothing is marked SIMULATED. Resource/location pairs without a complete planning policy get a forecast but no plan (an empty plan with a warning). Real forecasts with a simulated optimization (the first integration step) still work: set `ML_SCHEMA_VERSION=1.0` and `ML_OPTIMIZE_CLIENT=mock` in `.env`; the recommendations are then marked SIMULATED.

## Build

`.\start.ps1` (or `./start.sh`, or `docker compose up -d --build`) builds the image. Two ways:

- **Online (default).** The build downloads the pinned packages from PyPI and the PyTorch CPU index, with hashes checked, and the pinned model from the Hugging Face Hub. Internet is needed only during the build, about 1 GB, a few minutes. The running container never downloads anything (`HF_HUB_OFFLINE=1`).
- **Offline (opt-in).** If HTTPS inside Docker is blocked, first run this on the host:

  ```powershell
  python ml-service\docker\vendor.py   # once: fetches and verifies the wheels and the model into ml-service\vendor (~320 MB)
  ```

  The build then installs from `ml-service\vendor` and needs no network. `start.ps1` says when it uses it.

  An example is this development machine: the antivirus (Avast Web Shield) inspects HTTPS from containers, and containers do not trust its certificate. The host trusts it, so downloading on the host works. `ml-service/vendor/` is git-ignored.

  When the online build fails, `start.ps1` and `start.sh` print the `vendor.py` command.

To change a dependency, edit `requirements.txt` and run `python ml-service\docker\vendor.py --lock`. This needs `uv`, which resolves for Linux rather than for the host. Then rebuild.

## Tests

Person 2's tests: `pytest` from `ml-service/src/ml` (`pytest.ini` there skips two manual scripts). They need the packages above plus `pytest` and `httpx`. One way is to run them inside the built image:

```powershell
docker run --rm -u root -v "${PWD}\ml-service\src\ml:/work" -w /work --entrypoint sh firstaid-ml -c "pip install -q pytest==8.4.2 httpx==0.29.0 && python -m pytest -p no:cacheprovider"
```

Tested on 10.12.2026: 29 passed. On this machine the test packages came from a local wheel folder, because of the HTTPS issue above.

## Measured (10.12.2026, Windows 10 host, Docker Desktop, CPU only, `OMP_NUM_THREADS=2`)

| What | Time |
|---|---|
| Container start to `/ready` | about 14 s, mostly importing PyTorch. Loading the model itself takes 0.15 s. |
| Forecast 2.0 with a planning policy (calibration: up to 30 backtests plus the forecast) | 0.30–0.52 s |
| Forecast 2.0 without a policy (one model call) | 0.015–0.02 s |
| Optimize 2.0 (decision engine) | 0.001–0.012 s |
| Full morning run on the demo data: 18 pairs, all with a policy, forecast and optimize | 7–8 s |
| Memory of the ML container | about 340 MB after the runs |

`ML_TIMEOUT_SECONDS=30` stays: the slowest call, a calibrated forecast, takes about 0.5 s.

Image size: about 2 GB, mostly CPU PyTorch.
