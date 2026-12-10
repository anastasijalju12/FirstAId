# FirstAId

FirstAId plans the stock and early procurement of medicines and medical equipment for a health institution. It does the following:

- keeps stock by location and batch, with a full movement history;
- forecasts consumption with a machine-learning model;
- turns the forecasts into purchase or transfer recommendations. A person accepts, modifies or rejects each one; nothing is ordered automatically.

It raises alerts for expiring, expired and low stock, delayed deliveries and predicted shortages. Local users (wards) send order requests that administrators approve.

> All demo data is synthetic. Forecasts and recommendations come from the ML service in `ml-service/` (person 2's model and decision engine). A built-in mock is only a fallback; its results are marked **SIMULATED** and are arithmetic, not predictions.

More documentation:

- [docs/USER_GUIDE.md](docs/USER_GUIDE.md): the app page by page, for administrators and local users.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, data model, stock rules, jobs and ML integration.
- [docs/ML_CONTRACT.md](docs/ML_CONTRACT.md): the JSON contract between the backend and the ML service (1.0 and 2.0).
- [docs/DECISIONS.md](docs/DECISIONS.md): design decisions with their reasons, in the order they were made.
- [docs/SPEC.md](docs/SPEC.md): the original specification.

## Contents

```
backend/      FastAPI + SQLAlchemy 2 + Alembic (Python 3.12), the demo seed and CLI
frontend/     React 19 + TypeScript + Vite + Tailwind + Recharts, served by nginx in Docker
ml-service/   ML service: forecasting model and decision engine (origin in ml-service/UPSTREAM.md) and its Docker build
docs/         user guide, architecture, ML contract, decisions, original spec
docker-compose.yml        PostgreSQL + backend + frontend + ML service
docker-compose.mock.yml   fallback without the ML service (simulated planning)
start.ps1 / start.sh      one-command start (Windows / Linux and macOS)
```

## Quick start

You need Docker Desktop (tested with engine 29.10 and Compose v5.8 on Windows 10) and git. On Linux or macOS, `start.sh` also needs `python3` and `curl`.

```powershell
git clone <this repository> FirstAId
cd FirstAId
.\start.ps1          # Windows (PowerShell)
```

On Linux or macOS, run `./start.sh` instead. Run everything from the cloned folder, the one that contains `start.ps1` and `docker-compose.yml`.

The first start does the following, in several minutes:

1. Builds the images. The ML service downloads its pinned Python packages (CPU PyTorch and others, hash-checked) and the `amazon/chronos-bolt-tiny` model (checked by SHA-256), about 1 GB. Internet is needed only for this build.
2. Loads the demo data. This takes about 1.5 minutes.
3. Opens **http://localhost:8080**.

Later starts take seconds.

**Sign in** as `admin@firstaid.example`, or as a local user: `emergency.department@firstaid.example`, `surgery.ward@firstaid.example`. The passwords are generated on the first start and kept in `.env` (`SEED_DEMO_ADMIN_PASSWORD`, `SEED_DEMO_LOCAL_PASSWORD`); they are never printed.

| Task | Command |
|---|---|
| Stop (data kept) | `docker compose down` |
| Start again | `.\start.ps1` (or `./start.sh`, or `docker compose up -d --build`) |
| Wipe the data and load the demo again | `docker compose down -v`, then `.\start.ps1` |
| Logs and status | `docker compose logs -f backend`, `docker compose ps` |
| Without the ML service (simulated planning) | `.\start.ps1 -MockML` or `./start.sh --mock-ml` |
| Do not open a browser | `.\start.ps1 -NoBrowser` or `./start.sh --no-browser` |

### What `start.ps1` / `start.sh` do

1. **Check Docker.**
2. **Create `.env`** from `.env.example` if it is missing. Then fill in what is empty with random values: `POSTGRES_PASSWORD`, `JWT_SECRET` and the two demo passwords. `SEED_DEMO` is set to `true` if it is empty. When a local `backend/.env` has demo passwords, the same ones are used, so the demo sign-ins match in both setups.
3. **Build and start.** Run `docker compose up -d --build`, adding `docker-compose.mock.yml` with `-MockML`. If `ml-service/vendor/` holds the offline ML inputs, they say so and the build uses them.
4. **Wait** until the app answers, then open it.

If `.env` is filled in, `docker compose up -d --build` alone does the same.

### Containers

| Container | What | Published |
|---|---|---|
| `db` | PostgreSQL 16, data in the `pgdata` volume | no |
| `ml` | ML service (FastAPI, one worker, model baked into the image) on port 8001 | no |
| `backend` | FastAPI on port 8000; on start it migrates, seeds an empty database (if `SEED_DEMO=true`) and runs the daily refresh | no |
| `frontend` | nginx: the web app, and `/api` forwarded to the backend on the same address (so the sign-in cookie works) | `WEB_PORT` (8080) |

The backend waits until `db` and `ml` are healthy.

**For real use** (not the demo):

1. Set `SEED_DEMO=false` before the first start.
2. Create the first administrator in one of two ways:
   - set `FIRST_ADMIN_EMAIL` and `FIRST_ADMIN_PASSWORD` in `.env`;
   - or run `docker compose run --rm backend python -m app.cli create-admin`.
3. Set `COOKIE_SECURE=true` behind HTTPS.

### The ML service

The `ml` container runs the code in `ml-service/src/ml`: the Chronos-Bolt-Tiny forecasting model, the adaptive safety stock and the decision engine, with contract 2.0.

- **Origin.** The code was copied from person 2's repository (branch `contract-v2`). FirstAId is now its main source; see [ml-service/UPSTREAM.md](ml-service/UPSTREAM.md).
- **Offline build.** If HTTPS inside Docker is blocked (for example by an antivirus that inspects it), run `python ml-service\docker\vendor.py` once on the host. It downloads and verifies the same inputs into `ml-service\vendor\` (about 320 MB, git-ignored). The build then needs no network.
- **More:** details, tests and measured timings are in [ml-service/docker/README.md](ml-service/docker/README.md).

### Fallback without the ML service

`.\start.ps1 -MockML` (or `./start.sh --mock-ml`) starts the app without the `ml` container. Forecasts and recommendations then come from the built-in mock: fixed rules, every result marked **SIMULATED**.

- A plain `.\start.ps1` switches back.
- If the mock made the daily run on the same day, the backend runs it again with the real ML when it starts. The simulated recommendations and the mock's ML alerts are then replaced.
- Older history made in mock mode stays marked SIMULATED.

## The demo data

On the first start with an empty database and `SEED_DEMO=true`, the backend runs `app/seed.py`. The seed works like this:

- It simulates 210 days of a synthetic health centre day by day, through the same services the API uses. So every stock balance equals the sum of its movements.
- A central pharmacy warehouse buys from three suppliers and tops up two ward stores, the Emergency Department and the Surgery Ward.
- Each ward's user records daily consumption. Some medicines have a winter rise, and there is one week of high infusion use.
- The seed never runs on a database that already has data.

It is built so that each feature has one clear example and the lists stay short:

- **The ML service, through the normal daily refresh at the end:**
  - proposes a purchase of Amoxicillin for the Emergency Department (winter demand; the last order was not placed);
  - proposes a transfer of Ceftriaxone from central to the Surgery Ward, plus a purchase for the rest;
  - raises a predicted-shortage alert for each.

  The other medicine and location pairs need no action.
- **Rule alerts:**
  - an expired Paracetamol batch at the Emergency Department (try **Write off**);
  - an Ibuprofen batch expiring in 12 days;
  - a delayed infusion pump delivery.
- **History:**
  - an earlier ML purchase that was accepted and received, and an ML transfer that was rejected with a reason;
  - order requests: one approved and delivered, one rejected, one waiting;
  - an expired batch written off, a stock count correction, a partly received purchase order, and deliveries in transit.

Measured with the real ML service on the development machine: 5 open alerts (1 critical, 2 high, 2 medium) and 3 pending recommendations.

Some examples depend on the ML outputs, so another machine may show slightly different results:

- The ML examples and the earlier accepted purchase come from the ML service.
- Those outputs also change how stock develops afterwards, for example whether part of the short-dated Paracetamol lot is still there when it expires.
- If the first start ran with `-MockML`, the seed makes no ML history, and the demo is less complete. Start again with `docker compose down -v` and `.\start.ps1`.

## Run locally for development (tested on Windows 10)

You need PostgreSQL 16 on `localhost:5432`, Python 3.12 and Node.js 24 or newer (tested with 26).

### 1. Databases

`firstaid_test` is wiped by the test suite, so never point it at real data.

```sql
CREATE ROLE firstaid LOGIN PASSWORD 'choose-a-password';
CREATE DATABASE firstaid OWNER firstaid;
CREATE DATABASE firstaid_test OWNER firstaid;
```

### 2. Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env      # then set the password in DATABASE_URL and TEST_DATABASE_URL, and JWT_SECRET
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m app.seed --reset      # demo data; needs the ML service below for the ML examples
.venv\Scripts\python -m app.cli create-admin  # first administrator; asks for the password
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

The ML service for local development runs in Docker on `127.0.0.1:8001`. Run this from the project folder; it needs the root `.env`, which `start.ps1` creates:

```powershell
docker compose run -d --rm -p 127.0.0.1:8001:8001 --name firstaid-ml-dev ml
```

To work without it, set `ML_CLIENT=mock` in `backend/.env`. Planning is then simulated and marked SIMULATED.

- **API:** http://localhost:8000/api/v1. Interactive docs are at http://localhost:8000/docs, and the health check is at `/health`.
- **Demo data again:** `python -m app.seed --reset` empties all tables and loads the demo again.
- **Other commands:**
  - `python -m app.cli list-users` lists the users.
  - `python -m app.cli create-demo-users` creates the demo users when `SEED_DEMO_ADMIN_PASSWORD` and `SEED_DEMO_LOCAL_PASSWORD` (at least 10 characters each) are set in `backend/.env`.
  - `python -m app.cli fix-ml-alert-flags` unmarks ML alerts that a real run raised again after the mock.

### 3. Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The dev server forwards `/api` to `http://localhost:8000`; set `VITE_API_PROXY_TARGET` for another address.

## Tests

**Backend** (needs `TEST_DATABASE_URL`; the tests use the mock and a fake HTTP ML service, never the real one):

```powershell
cd backend
.venv\Scripts\python -m pytest
```

They cover:

- stock operations and ledger consistency, including concurrent updates, and the expired write-off;
- procurement and receipts, planning policies and their recalculation;
- the ML contract 1.0 and 2.0, with the example payloads of `docs/ML_CONTRACT.md`;
- recommendations and alerts, and the daily refresh (catch-up, retries, lock, mock then real);
- the end-to-end acceptance scenario;
- sign-in, access per role, order requests, notifications and version conflicts;
- that every API call in the frontend matches a backend route;
- the demo seed.

**ML service** (person 2's tests, inside the built `ml` image; Compose names it `<folder>-ml`, here `firstaid-ml`):

```powershell
docker run --rm -u root -v "${PWD}\ml-service\src\ml:/work" -w /work --entrypoint sh firstaid-ml -c "pip install -q pytest==8.4.2 httpx==0.29.0 && python -m pytest -p no:cacheprovider"
```

**Frontend:** `cd frontend; npm run build` type-checks and builds.

## Configuration

The backend reads environment variables, or `backend/.env` when run locally (see `backend/.env.example`). Docker Compose reads the root `.env` (see `.env.example`) and passes the settings in the last column to the containers. Never commit `.env` files.

| Variable | Default | Meaning | Docker |
|---|---|---|---|
| `POSTGRES_PASSWORD` | (required) | Password of the database in the `db` container | `.env` |
| `JWT_SECRET` | (required in production) | Signs the session cookie, at least 32 characters | `.env` |
| `WEB_PORT` | `8080` | Port of the web app | `.env` |
| `APP_ENV` | `development` (Docker: `production`) | `development`, `test` or `production` | `.env` |
| `DATABASE_URL` | local `firstaid` database | PostgreSQL connection (`postgresql+psycopg://...`) | set by compose |
| `TEST_DATABASE_URL` | (none) | Database used and wiped by pytest; its name must contain `test` | no |
| `SESSION_HOURS` | `8` | How long a sign-in lasts (1–72) | `.env` |
| `COOKIE_SECURE` | `false` | `true` when served over HTTPS | `.env` |
| `LOGIN_FREE_ATTEMPTS` | `5` | Failed sign-ins in a row before each further attempt must wait (doubling, max 15 min) | no |
| `CORS_ORIGINS` | `http://localhost:5173,http://localhost:3000` | Allowed browser origins | set by compose |
| `ML_CLIENT` | `http` | `http`: the ML service; `mock`: simulated fallback | set by compose (`http`; `mock` with `-MockML`) |
| `ML_SERVICE_URL` | `http://localhost:8001` | Address of the ML service | set by compose (`http://ml:8001`) |
| `ML_SCHEMA_VERSION` | `2.0` | Contract sent: `2.0` (policies, calibration, donor forecasts) or `1.0` | `.env` |
| `ML_OPTIMIZE_CLIENT` | `same` | `mock` keeps optimization simulated while forecasts come from the ML service | `.env` |
| `ML_TIMEOUT_SECONDS` | `30` | Timeout of one ML call | `.env` |
| `ALLOW_MOCK_ML_IN_PRODUCTION` | `false` | In production the mock is refused unless this is `true` | set by `docker-compose.mock.yml` |
| `ML_THREADS` | `2` | CPU threads of the model (`OMP_NUM_THREADS` in the `ml` container) | `.env` |
| `DAILY_REFRESH_ENABLED` | `true` | Run "refresh all recommendations" every day | `.env` |
| `DAILY_REFRESH_TIME` | `06:00` | Local time of the daily run | `.env` |
| `APP_TIMEZONE` | `Europe/Belgrade` | Time zone of the daily run and of the planning cutoff | `.env` |
| `EXPIRY_WARNING_DAYS` | `30` | How early "expiring soon" alerts are raised | no |
| `CURRENCY` | `RSD` | Currency label of prices and stock value | no |
| `SEED_DEMO` | `false` (`.env.example` and the start scripts: `true`) | Load the demo data into an empty database on start | `.env` |
| `SEED_DEMO_ADMIN_PASSWORD`, `SEED_DEMO_LOCAL_PASSWORD` | (none) | Passwords of the demo users; no demo users without them | `.env` |
| `FIRST_ADMIN_EMAIL`, `FIRST_ADMIN_PASSWORD` | (none) | Create this administrator on start if there is none | `.env` |
| `FIRST_ADMIN_NAME` | `Administrator` | Name of that administrator | no |
| `CHRONOS_MODEL_DIR` | `/opt/models/chronos-bolt-tiny` in the image | Where the ML service loads the model from | image |
| `VITE_API_PROXY_TARGET` | `http://localhost:8000` | Backend address for `npm run dev` | no |

"no" in the last column means Docker Compose does not pass the variable. In Docker the default applies; to change it, add it to the backend's `environment` in `docker-compose.yml`.

## Troubleshooting

- **The first build fails while downloading the ML packages or model** (`CERTIFICATE_VERIFY_FAILED` or similar). Something inspects HTTPS inside Docker, such as antivirus web protection. Run `python ml-service\docker\vendor.py` on the host, then start again; `start.ps1` / `start.sh` print this hint. You can also pause the HTTPS scanning during the first build. Or start without the ML service with `-MockML`.
- **"Docker is not running".** Start Docker Desktop and wait for "Engine running".
- **502 Bad Gateway right after a restart.** The backend is still starting (migrations, or the first-start seed). nginx looks the backend up again every 10 s, so the page works once the backend is healthy. Check with `docker compose ps` and `docker compose logs backend`.
- **SIMULATED tags after switching from `-MockML` to a normal start.** The backend redoes today's mock-made daily run with the real ML when it starts, so they go away within a minute. Older mock history stays marked. For a clean demo: `docker compose down -v`, then `.\start.ps1`.
- **"limited_data" on a forecast.** This is the ML service's honest note that its calibration had few backtest errors. It always sees at most 15, while proving a 95% service level would need about 100.
  - **"Only N backtest errors; the safety stock is the institutional minimum".** The resource has too little history; the safety stock falls back to the policy minimum. The backend sends up to 365 days of history.
  - **"N calibration samples; a 95.0% service level is not proven by them".** This appears on every calibrated forecast and is not an error.
- **A resource gets a forecast but no recommendation.** Its planning policy is incomplete: one of criticality, minimum stock, coverage days or lead time is missing. Complete it on **Planning policies**. Reusable equipment is never planned by the ML service; order it by hand.
- **Demo shows fewer examples than listed above.** See [The demo data](#the-demo-data); a clean start with `docker compose down -v` helps when the first start used `-MockML`.
