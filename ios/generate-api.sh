#!/bin/sh
# Rebuilds ForgeLab/Generated, the API client, from shared/openapi.json. Run it after the server's
# `make openapi` changes that file.
set -e
cd "$(dirname "$0")"
spec="$(mktemp -d)/openapi.json"
python3 prepare_api.py < ../shared/openapi.json > "$spec"
swift run --package-path Tools swift-openapi-generator generate "$spec" \
  --config openapi-generator-config.yaml --output-directory ForgeLab/Generated
