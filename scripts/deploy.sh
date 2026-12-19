#!/usr/bin/env bash
# Installed outside both checkouts. Only staging follows main. See docs/DEPLOYMENT.md.
set -euo pipefail
umask 077

die() { echo "deploy: $*" >&2; exit 1; }
env_name=${1:-}
case "$env_name" in
    staging) checkout=medical-rag-staging ;;
    production) checkout=medical-rag-app ;;
    *) die "usage: deploy.sh staging|production [--retry]" ;;
esac
[[ $# == 1 || ( $# == 2 && $2 == --retry ) ]] || die "unexpected argument"
image=ghcr.io/medorg12/medical-rag-app
state_root=${DEPLOY_STATE_ROOT:-/var/lib/medical-rag-deploy}
state=$state_root/$env_name
passed=$state_root/staging/passed
cd "${DEPLOY_ROOT:-/opt}/$checkout"
[[ -f .env && ! -L .env ]] || die "expected a regular .env in $PWD"
mkdir -p "$state"
exec 9>"$state/lock"
flock -n 9 || die "another $env_name deploy is running"

# Use explicit project/file names even if the host has other Compose settings.
compose=(docker compose -p "$checkout" -f docker-compose.yml)
if [[ $env_name == staging ]]; then
    compose+=(-f deploy/compose.staging.yml)
    mkdir -p "$passed"
fi

switch_to() {
    # Tracked production PDFs must stay readable by the container's non-root user.
    (umask 022; git checkout --quiet --detach "$1") &&
        APP_IMAGE="$image@$2" "${compose[@]}" up -d --no-deps --no-build --pull never \
            --wait --wait-timeout "${DEPLOY_WAIT_TIMEOUT:-300}" medical-rag
}

# Keep the two fields together across interruption. The temporary file is on the
# same filesystem and is readable only by the deploy user.
record_release() {
    local tmp
    tmp=$(mktemp .env.XXXXXXXX) || return 1
    if awk '!/^(APP_IMAGE|DEPLOY_COMMIT)=/' .env > "$tmp" &&
        printf 'APP_IMAGE=%s@%s\nDEPLOY_COMMIT=%s\n' "$image" "$digest" "$target" >> "$tmp" &&
        mv -f "$tmp" .env; then
        return 0
    fi
    rm -f "$tmp"
    return 1
}

current=$(sed -n 's/^DEPLOY_COMMIT=//p' .env)
ref=$(sed -n 's/^APP_IMAGE=//p' .env)
previous=${ref#*@}
if [[ -n "$current$ref" ]]; then
    [[ $current =~ ^[0-9a-f]{40}$ && $previous =~ ^sha256:[0-9a-f]{64}$ &&
       $ref == "$image@$previous" ]] || die "invalid release fields in .env"
fi

restore() {
    echo "Restoring $env_name $current"
    switch_to "$current" "$previous" || die "rollback failed; recovery will retry"
    rm -f "$state/pending"
}

# Recover before contacting GitHub, including after a reboot or failed rollback.
if [[ -f "$state/pending" && -n "$current" ]]; then
    restore
fi

git fetch --quiet origin main
if [[ $env_name == staging ]]; then
    target=$(git rev-parse origin/main)
    tag=sha-$target
else
    tag=production
fi

# Resolve once. Pull, Compose and rollback all use immutable registry digests.
digest=$(docker buildx imagetools inspect "$image:$tag" | awk '/^Digest:/ {print $2}') ||
    die "cannot resolve $tag (check CI, registry access or promotion)"
[[ $digest =~ ^sha256:[0-9a-f]{64}$ ]] || die "invalid image digest"
if [[ $env_name == production ]]; then
    [[ -f "$passed/$digest" ]] || die "no staging pass for $digest"
    target=$(cat "$passed/$digest")
fi
if [[ ! $target =~ ^[0-9a-f]{40}$ ]] || ! git merge-base --is-ancestor "$target" origin/main; then
    die "release is not on main"
fi

if [[ $# == 1 ]]; then
    if [[ $digest == "$previous" && $target == "$current" &&
          ( $env_name == production || -f "$passed/$digest" ) ]]; then
        exit 0
    fi
    if [[ -f "$state/failed" && $(cat "$state/failed") == "$digest" ]]; then
        exit 0
    fi
fi

echo "Deploying $env_name $target $digest"
docker pull --quiet "$image@$digest" >/dev/null
revision=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image@$digest")
[[ $revision == "$target" ]] || die "image revision does not match $target"

validate() {
    if [[ $env_name == staging ]]; then
        python3 scripts/check_staging.py
    fi
}

touch "$state/pending"
if switch_to "$target" "$digest" && validate && record_release; then
    if [[ $env_name == staging ]]; then
        echo "$target" > "$state/pass.tmp"
        mv "$state/pass.tmp" "$passed/$digest"
    fi
    rm -f "$state/pending" "$state/failed"
    echo "Deployed $env_name $target $digest"
else
    echo "$digest" > "$state/failed"
    [[ -n "$current" ]] || die "first deployment failed; no previous deploy to restore"
    restore
    die "deployment failed; rolled back to $current"
fi
