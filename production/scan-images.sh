#!/bin/sh
set -eu

if [ "$#" -eq 0 ]; then
    echo "Usage: sh production/scan-images.sh IMAGE [IMAGE ...]" >&2
    exit 2
fi

scanner=$(docker image inspect aquasec/trivy:latest --format '{{index .RepoDigests 0}}')
work=$(mktemp -d /tmp/survey-trivy.XXXXXX)
trap 'rm -rf "$work"' EXIT HUP INT TERM
work=$(cd "$work" && pwd -P)
chmod 755 "$work"
mkdir -m 777 "$work/cache"
mkdir -p results/security

for image in "$@"; do
    name=$(printf '%s' "$image" | tr '/:@' '---')
    docker save --output "$work/image.tar" "$image"
    chmod 644 "$work/image.tar"
    report="results/security/${name}.txt"
    temporary_report="$work/report.txt"
    printf 'Checked UTC: %s\nImage: %s\nID: %s\nScanner: %s\n' \
        "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$image" \
        "$(docker image inspect "$image" --format '{{.Id}}')" "$scanner" > "$temporary_report"
    docker run --rm --pull never --user 65532:65532 \
        --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev,mode=1777 \
        --cap-drop ALL --security-opt no-new-privileges=true \
        --mount "type=bind,src=$work/image.tar,dst=/scan/image.tar,readonly" \
        --mount "type=bind,src=$work/cache,dst=/cache" \
        "$scanner" image --scanners vuln --severity HIGH,CRITICAL \
        --disable-telemetry --skip-version-check --no-progress \
        --cache-dir /cache --input /scan/image.tar >> "$temporary_report"
    mv "$temporary_report" "$report"
    printf 'Wrote %s\n' "$report"
done
