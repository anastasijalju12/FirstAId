
#!/usr/bin/env bash
#
# Start FirstAId in Docker with one command: ./start.sh
# Runs the app with the real ML service (contract 2.0). First time: fetches the ML inputs into ml/vendor (~400 MB).
# Fallback without the ML service (simulated planning, marked SIMULATED): ./start.sh --mock-ml
# - Creates/extends .env with random secrets where missing (never printed).
# - Builds and starts containers (docker compose up -d --build).
# - Waits until the app answers and opens it in the browser.
#
# Stop with: docker compose down
# Data is kept; docker compose down -v deletes it.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

NO_BROWSER=false
MOCK_ML=false

for arg in "$@"; do
    case "$arg" in
        --no-browser) NO_BROWSER=true ;;
        --mock-ml) MOCK_ML=true ;;
        *) echo "Unknown option: $arg (use --no-browser, --mock-ml)"; exit 1 ;;
    esac
done

# Check Docker
if ! docker info >/dev/null 2>&1; then
    echo "Docker is not running. Start Docker and try again."
    exit 1
fi

# Check Python
if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3 is required."
    exit 1
fi

ENV_FILE="$SCRIPT_DIR/.env"
BACKEND_ENV="$SCRIPT_DIR/backend/.env"

# Create .env if missing
if [[ ! -f "$ENV_FILE" ]]; then
    cp "$SCRIPT_DIR/.env.example" "$ENV_FILE"
fi

# Generate secrets and configure environment
python3 - "$ENV_FILE" "$BACKEND_ENV" <<'PY'
import sys
import re
import secrets
from pathlib import Path

env_file = Path(sys.argv[1])
backend_file = Path(sys.argv[2])

def read_env(path):
    values = {}
    if not path.exists():
        return values

    for line in path.read_text().splitlines():
        match = re.match(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$', line)
        if match:
            values.setdefault(match.group(1), match.group(2).strip())

    return values

def set_env_default(name, value):
    lines = env_file.read_text().splitlines()
    current = read_env(env_file).get(name)

    if current:
        return False

    pattern = re.compile(r'^\s*' + re.escape(name) + r'\s*=')

    indices = [i for i, line in enumerate(lines) if pattern.match(line)]

    if indices:
        lines[indices[-1]] = f"{name}={value}"
    else:
        lines.append(f"{name}={value}")

    env_file.write_text('\n'.join(lines) + '\n')
    return True

def new_secret(byte_count=32):
    return secrets.token_hex(byte_count)

# Secrets: generated once and stored in .env.
if set_env_default("POSTGRES_PASSWORD", new_secret(24)):
    print("Generated POSTGRES_PASSWORD in .env")

if set_env_default("JWT_SECRET", new_secret(48)):
    print("Generated JWT_SECRET in .env")

if not read_env(env_file).get("SEED_DEMO"):
    set_env_default("SEED_DEMO", "true")

# Reuse local demo passwords if available, otherwise generate random ones.
backend_values = read_env(backend_file)

for name in ("SEED_DEMO_ADMIN_PASSWORD", "SEED_DEMO_LOCAL_PASSWORD"):
    value = backend_values.get(name)

    if not value:
        value = new_secret(9)

    if set_env_default(name, value):
        print(f"Set {name} in .env")

PY

# Build and start containers
COMPOSE_FILES=(-f docker-compose.yml)
if [[ "$MOCK_ML" == true ]]; then
    COMPOSE_FILES+=(-f docker-compose.mock.yml)
    echo "Starting WITHOUT the ML service: planning results are simulated (marked SIMULATED)."
else
    VENDOR="$SCRIPT_DIR/ml/vendor"
    PINNED="$(sed -n 's/^ML_COMMIT = "\([0-9a-f]*\)".*/\1/p' "$SCRIPT_DIR/ml/vendor.py")"
    if [[ ! -d "$VENDOR/wheels" || ! -f "$VENDOR/model/chronos-bolt-tiny/REVISION"           || ! -f "$VENDOR/ml-src/PINNED_COMMIT" ]] || ! grep -q "$PINNED" "$VENDOR/ml-src/PINNED_COMMIT"; then
        echo "Fetching the ML service inputs (pinned and verified) into ml/vendor ..."
        python3 "$SCRIPT_DIR/ml/vendor.py" || { echo "ml/vendor.py failed. Without the ML service: ./start.sh --mock-ml"; exit 1; }
    fi
fi
docker compose "${COMPOSE_FILES[@]}" up -d --build

# Determine application port
PORT="$(python3 - "$ENV_FILE" <<'PY'
import sys
import re

for line in open(sys.argv[1]):
    match = re.match(r'^\s*WEB_PORT\s*=(.*)$', line)
    if match and match.group(1).strip():
        print(match.group(1).strip())
        break
else:
    print("8080")
PY
)"

URL="http://localhost:${PORT}"

echo
echo "Waiting for $URL"
echo "The first start loads demo data and can take a few minutes..."

# Wait for application readiness (HTTP 200 or 401)
DEADLINE=$((SECONDS + 600))
READY=false

while (( SECONDS < DEADLINE )); do
    CODE="$(curl -s -o /dev/null -w '%{http_code}' \
        --max-time 5 "$URL/api/v1/auth/me" 2>/dev/null || true)"

    if [[ "$CODE" == "200" || "$CODE" == "401" ]]; then
        READY=true
        break
    fi

    sleep 3
done

if [[ "$READY" != true ]]; then
    echo "Application is not ready yet."
    echo "Check backend logs with: docker compose logs backend"
    exit 1
fi

echo
echo "FirstAId is running at $URL"
echo "Demo sign-in: admin@firstaid.example"
echo "Password: SEED_DEMO_ADMIN_PASSWORD in .env"

# Open browser
if [[ "$NO_BROWSER" != true ]]; then
    if command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$URL" >/dev/null 2>&1 &
    else
        echo "Could not find xdg-open. Open $URL manually."
    fi
fi
