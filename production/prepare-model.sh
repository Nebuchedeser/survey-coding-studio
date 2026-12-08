#!/bin/sh
set -eu

file=Qwen2.5-7B-Instruct-Q4_K_M.gguf
url='https://registry.ollama.ai/v2/library/qwen2.5/blobs/sha256:2bada8a7450677000f678be90653b85d364de7db25eb5ea54136ada5f3933730'
checksum=2bada8a7450677000f678be90653b85d364de7db25eb5ea54136ada5f3933730
volume=survey-coding-studio-models
helper_image=python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

if [ "$#" -gt 1 ]; then
    echo "Usage: sh production/prepare-model.sh [PATH_TO_QWEN_GGUF]" >&2
    exit 2
fi
if [ "$#" -eq 1 ]; then
    input="$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")"
else
    work=$(mktemp -d /tmp/survey-model.XXXXXX)
    trap 'rm -rf "$work"' EXIT HUP INT TERM
    work=$(cd "$work" && pwd -P)
    input="$work/$file"
    curl --fail --location --retry 2 \
        "$url" \
        --output "$input"
fi

if command -v sha256sum >/dev/null 2>&1; then
    printf '%s  %s\n' "$checksum" "$input" | sha256sum -c -
else
    printf '%s  %s\n' "$checksum" "$input" | shasum -a 256 -c -
fi

docker volume create "$volume" >/dev/null
docker run --rm --pull never --network none \
    --mount "type=bind,src=$input,dst=/input.gguf,readonly" \
    --mount "type=volume,src=$volume,dst=/models" \
    "$helper_image" sh -c 'cp /input.gguf "/models/$1.tmp" &&
        chmod 644 "/models/$1.tmp" &&
        mv "/models/$1.tmp" "/models/$1"' sh "$file"
printf 'Prepared %s in %s\n' "$file" "$volume"
