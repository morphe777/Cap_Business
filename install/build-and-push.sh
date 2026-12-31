#!/bin/bash
# Builds the image for linux/amd64, runs the full trial on it, then pushes it to Docker Hub, tagged with the
# version and "latest". Only from a clean commit carrying the tag vVERSION: each image matches one commit.
#
#   install/build-and-push.sh            # build + trial + push
#   install/build-and-push.sh --no-push  # build + trial only
set -euo pipefail

IMAGE="morphe777/cap-business"
PLATFORM="linux/amd64"
# linux/amd64 manifest of the index pinned in the Dockerfile: the legacy builder could otherwise reuse a local
# variant of another platform stored under the index digest.
PYTHON_IMAGE_AMD64="python:3.12-slim@sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217"
cd "$(dirname "$0")/.."

VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)
docker info > /dev/null 2>&1 || { echo "Docker not reachable"; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo "Uncommitted changes: commit first"; exit 1; }
[ "$(git describe --exact-match --tags HEAD 2>/dev/null)" = "v$VERSION" ] || { echo "HEAD is not tagged v$VERSION"; exit 1; }
COMMIT=$(git rev-parse --short HEAD)

echo "Build $IMAGE:$VERSION ($PLATFORM, $COMMIT)"
docker build --platform "$PLATFORM" \
    --build-arg PYTHON_IMAGE="$PYTHON_IMAGE_AMD64" \
    --build-arg VERSION="$VERSION" \
    --build-arg CAP_COMMIT="$COMMIT" \
    --build-arg BUILD_DATE="$(date -u +"%Y-%m-%dT%H:%M:%SZ")" \
    -t "$IMAGE:$VERSION" -t "$IMAGE:latest" .

echo "Checks"
[ "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$IMAGE:$VERSION")" = "$PLATFORM" ] || { echo "Unexpected platform"; exit 1; }
CAP_TEST_IMAGE="$IMAGE:$VERSION" uv run pytest -q -n 0 tests/test_docker.py

if [ "${1:-}" = "--no-push" ]; then echo "Built (not pushed): $IMAGE:$VERSION"; exit 0; fi
docker push "$IMAGE:$VERSION"
docker push "$IMAGE:latest"
echo "Pushed: $IMAGE:$VERSION and $IMAGE:latest"
