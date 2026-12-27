#!/bin/sh
# Install the two images already built on this machine the way docs/install.md says, then use the result.
#   docker_check.sh IMAGE FOLDER     IMAGE is ghcr.io/kisheng/austringer:<version>; FOLDER is new and empty
set -eu
image="$1"; folder="$2"; here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$folder/austringer"
cd "$folder"
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/austringer:/setup" "$image" init /setup --docker > init.txt
APPROVER_PASSWORD="$(sed -n 's/^Approver password: *//p' init.txt)"
export APPROVER_PASSWORD
token="$(sed -n 's/^Agent token: *//p' init.txt)"
cd austringer
mkdir sites/windowed
cp sites/example/TERMS.md sites/windowed/
printf 'site: windowed\norigins: [https://example.com]\nmode: read\nbrowser: window\n' > sites/windowed/site.yaml
if docker compose --profile window up -d --wait && python3 "$here/install_check.py" http "$token" windowed \
    && [ "$(stat -c %u audit/audit.jsonl)" = "$(id -u)" ]; then
  docker compose --profile window down
else
  docker compose --profile window logs --tail 60
  exit 1
fi
