#!/usr/bin/env bash
# Install a built Questless package somewhere clean and take a newcomer's first steps with it.
# Usage: try-install.sh path/to/questless.whl
set -euo pipefail
wheel=$(realpath "$1")
port=8791
cd "$(mktemp -d)"
uv venv --quiet env
uv pip install --quiet --python env/bin/python "$wheel"
export PATH="$PWD/env/bin:$PATH"

questless --version
questless run iron_shortage --days 30 --brief > run.txt
grep "guild_supply" run.txt
for template in town station; do
  questless new "my-$template" --template "$template"
  cd "my-$template"
  questless serve --port "$port" --save save.json &
  server=$!
  trap 'kill "$server" 2>/dev/null || true' EXIT
  curl --silent --show-error --fail --retry 20 --retry-connrefused --retry-delay 1 \
    "http://localhost:$port/v1/world" > /dev/null
  curl --silent --show-error --fail -H "Content-Type: application/json" -d '{"days": 14}' \
    "http://localhost:$port/v1/step" | grep '"C-0001"'
  curl --silent --show-error --fail "http://localhost:$port/" | grep "game.js"
  kill "$server"
  wait "$server" || true
  questless replay save.json
  questless web
  test -s web/questless-engine.json
  test -s web/questless-LICENSE.txt
  # The world must start again with nothing but Python and the ark: no Questless, no network.
  questless ark make save.json --out world.ark --game game
  env -i PATH=/usr/bin:/bin python3 -I world.ark check | grep "adds up"
  env -i PATH=/usr/bin:/bin python3 -I world.ark drill | grep "started again"
  cd ..
done
echo "A fresh install works."
