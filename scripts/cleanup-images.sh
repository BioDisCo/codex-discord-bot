#!/usr/bin/env bash
# Remove only explicitly known transient image references after a successful
# installation. Never prune all images/volumes or force removal of a parent.
set -euo pipefail
[[ $(id -u) != 0 && $(id -un) == codex ]] || exit 1
live=localhost/codex-channel:6
math=localhost/codex-discord-math:3.1
live_id=$(podman image inspect --format '{{.Id}}' "$live")
math_id=$(podman image inspect --format '{{.Id}}' "$math")
for tag in localhost/codex-channel:lean-candidate localhost/codex-channel:lean-cache; do
    podman image exists "$tag" || continue
    id=$(podman image inspect --format '{{.Id}}' "$tag")
    if [[ $id == "$live_id" || $id == "$math_id" ]]; then
        podman untag "$tag" "$tag" || echo "Could not remove redundant alias $tag" >&2
    else
        # When an image is still referenced (including as a parent), leave it.
        podman rmi --no-prune "$tag" || echo "Keeping referenced cache image $tag" >&2
    fi
done
# Only previously recorded transient IDs may be passed here; never remove a
# tagged image by ID. This also handles a failed candidate retagged by a build.
for id in "$@"; do
    [[ $id =~ ^(sha256:)?[a-f0-9]{64}$ ]] || continue
    [[ $id != "$live_id" && $id != "$math_id" ]] || continue
    podman image exists "$id" || continue
    tags=$(podman image inspect --format '{{json .RepoTags}}' "$id")
    [[ $tags == '[]' || $tags == null ]] || continue
    podman rmi --no-prune "$id" || echo "Keeping referenced old candidate $id" >&2
done
