#!/usr/bin/env bash
set -euo pipefail

backend_dir="${1:?usage: smoke-backend.sh <backend-dir> [tesseract-dir]}"
tesseract_dir="${2:-}"
port=47690

native() {
  if command -v cygpath > /dev/null; then cygpath -m "$1"; else echo "$1"; fi
}

exe="$backend_dir/cardlister-backend"
[ -f "$exe.exe" ] && exe="$exe.exe"

scratch="${RUNNER_TEMP:-$(mktemp -d)}/cardlister-smoke-$RANDOM"
data="$scratch/data"
mkdir -p "$data"

export CARDLISTER_DATA_DIR="$(native "$data")"
export CARDLISTER_PORT="$port"
if [ -n "$tesseract_dir" ]; then
  tesseract_cmd="$tesseract_dir/bin/tesseract"
  [ -f "$tesseract_cmd.exe" ] && tesseract_cmd="$tesseract_cmd.exe"
  export TESSERACT_CMD="$(native "$tesseract_cmd")"
  export TESSDATA_PREFIX="$(native "$tesseract_dir/tessdata")"
fi

"$exe" > "$scratch/backend.log" 2>&1 &
pid=$!

stop() {
  case "$(uname -s)" in
    MINGW* | MSYS* | CYGWIN*) taskkill //F //IM cardlister-backend.exe > /dev/null 2>&1 || true ;;
    *) kill "$pid" 2> /dev/null || true ;;
  esac
}
trap stop EXIT

healthy=""
for _ in $(seq 1 180); do
  if curl -sf "http://127.0.0.1:$port/api/health" || curl -sf -o /dev/null "http://127.0.0.1:$port/"; then
    healthy=1
    break
  fi
  sleep 1
done
echo

info="$(curl -sf "http://127.0.0.1:$port/api/app/info" || true)"
echo "app info: ${info:-unavailable}"
cat "$scratch/backend.log"

if [ -z "$healthy" ]; then
  echo "frozen backend never answered HTTP" >&2
  exit 1
fi
if [ ! -f "$data/inventory.db" ]; then
  echo "frozen backend ignored CARDLISTER_DATA_DIR" >&2
  exit 1
fi
if [ -n "$tesseract_dir" ] && [ -n "$info" ] && ! echo "$info" | grep -q '"available":true'; then
  echo "frozen backend cannot run the bundled tesseract" >&2
  exit 1
fi
echo "smoke test passed"
