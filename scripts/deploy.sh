#!/usr/bin/env bash
# Deploys the image CI published to GHCR for a commit of main. Run by
# medical-rag-deploy.timer on the production VM; see docs/DEPLOYMENT.md.
#
#   deploy.sh          follow main: deploy origin/main's image if it isn't running yet
#   deploy.sh <commit> deploy that commit's image, e.g. a rollback (stop the timer first,
#                      or the next tick moves production back to main)
#
# The checkout is moved to the deployed commit, so docker-compose.yml always matches the
# image, and APP_TAG in .env records what is running. If the new container does not become
# healthy, the previous commit is restored and the failed commit is skipped until main moves.
set -euo pipefail

IMAGE=ghcr.io/medorg12/medical-rag-app
SERVICE=medical-rag
APP_DIR="${DEPLOY_APP_DIR:-/opt/medical-rag-app}"
STATE_DIR="${STATE_DIRECTORY:-/var/lib/medical-rag-deploy}"
WAIT_TIMEOUT="${DEPLOY_WAIT_TIMEOUT:-300}"

log() { echo "deploy: $*"; }
die() { echo "deploy: $*" >&2; exit 1; }

# The commit whose image .env says is deployed, or nothing before the first deploy.
deployed_commit() { sed -n 's/^APP_TAG=sha-\([0-9a-f]\{40\}\)$/\1/p' .env | tail -n 1; }

set_app_tag() {
    if grep -q '^APP_TAG=' .env; then
        sed -i "s/^APP_TAG=.*/APP_TAG=$1/" .env
    else
        printf '\nAPP_TAG=%s\n' "$1" >>.env
    fi
}

# Chained with && because callers test the result, which disables set -e inside.
switch_to() {
    git checkout --quiet --detach "$1" &&
        APP_TAG="sha-$1" docker compose up -d --no-deps --no-build --pull never \
            --wait --wait-timeout "$WAIT_TIMEOUT" "$SERVICE"
}

# Keeps the running image and the one before it, for a quick rollback.
prune_images() {
    docker image ls "$IMAGE" --format '{{.Tag}}' |
        grep -E '^sha-[0-9a-f]{40}$' |
        grep -vxF -e "sha-$1" -e "sha-${2:-none}" |
        while read -r tag; do docker image rm "$IMAGE:$tag" >/dev/null 2>&1 || true; done
}

main() {
    cd "$APP_DIR"
    [[ -f .env ]] || die "$APP_DIR/.env is missing"
    mkdir -p "$STATE_DIR"
    exec 9>"$STATE_DIR/lock"
    flock -n 9 || { log "another deploy is running"; exit 0; }

    local current
    current=$(deployed_commit)
    # A timeout or reboot can leave the container and checkout ahead of .env.
    # Restore the last healthy version even if GitHub is currently unreachable.
    if [[ -f "$STATE_DIR/pending" && -n "$current" ]]; then
        log "recovering interrupted deployment at $current"
        switch_to "$current" || die "recovery failed; $SERVICE may be down"
        rm -f "$STATE_DIR/pending"
    fi

    git fetch --quiet origin main
    local explicit=false target
    if [[ $# -gt 0 ]]; then
        explicit=true
        [[ $# == 1 ]] || die "usage: deploy.sh [commit]"
        target=$(git rev-parse --verify --quiet --end-of-options "$1^{commit}") || die "unknown commit: $1"
        git merge-base --is-ancestor "$target" origin/main || die "$target is not on main"
    else
        target=$(git rev-parse origin/main)
    fi

    if ! $explicit && [[ "$target" == "$current" ]]; then
        exit 0
    fi
    if ! $explicit && [[ "$(cat "$STATE_DIR/failed" 2>/dev/null)" == "$target" ]]; then
        exit 0 # logged when it failed; retried once main moves on, or by hand
    fi

    # Checking out an older tree without the script would break future timer runs.
    git cat-file -e "$target:scripts/deploy.sh" || die "$target lacks deployment support"
    local ref="$IMAGE:sha-$target"
    if ! docker manifest inspect "$ref" >/dev/null 2>&1; then
        if $explicit; then die "$ref is not in the registry"; fi
        # CI is still building it, or its tests failed. Log once per commit, not every tick.
        if [[ "$(cat "$STATE_DIR/waiting" 2>/dev/null)" != "$target" ]]; then
            log "waiting for CI to publish $ref"
            echo "$target" >"$STATE_DIR/waiting"
        fi
        exit 0
    fi

    log "deploying $target (running: ${current:-unknown})"
    docker pull --quiet "$ref" >/dev/null

    touch "$STATE_DIR/pending"
    if switch_to "$target" && set_app_tag "sha-$target"; then
        rm -f "$STATE_DIR/pending" "$STATE_DIR/failed" "$STATE_DIR/waiting"
        if [[ "$target" != "$current" ]]; then
            prune_images "$target" "$current" || true
        fi
        log "deployed $target"
        exit 0
    fi

    echo "$target" >"$STATE_DIR/failed"
    if [[ -z "$current" ]]; then
        die "deploy of $target failed and there is no previous deploy to roll back to"
    fi
    log "deploy of $target failed; rolling back to $current"
    switch_to "$current" || die "ROLLBACK to $current FAILED; $SERVICE may be down"
    rm -f "$STATE_DIR/pending"
    die "deploy of $target failed; rolled back to $current"
}

# Everything runs inside main, which bash reads in full before it starts. The script then
# keeps running its own version after git checkout replaces this file.
main "$@"
