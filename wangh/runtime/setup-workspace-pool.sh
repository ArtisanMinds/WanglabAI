#!/usr/bin/env bash
set -Eeuo pipefail

migrate_existing=false
if [[ "${1:-}" == "--migrate-existing" ]]; then
    migrate_existing=true
    shift
fi

image="${1:-/home/SATA/WanglabAI/wanglab-harness.img}"
mountpoint="${2:-/home/SATA/WanglabAI/wanglab-harness}"
size="${3:-1T}"

if ((EUID != 0)); then
    echo "setup-workspace-pool.sh must run as root" >&2
    exit 1
fi

for command in mount umount mountpoint findmnt blkid numfmt install find cp diff sync mv date stat truncate; do
    command -v "$command" >/dev/null
done

if [[ "$image" != /* || "$mountpoint" != /* || "$mountpoint" == "/" ]]; then
    echo "workspace image and mountpoint must be safe absolute paths" >&2
    exit 1
fi
if [[ "$image" == "$mountpoint" || "$image" == "$mountpoint/"* ]]; then
    echo "workspace image must live outside the mounted pool" >&2
    exit 1
fi

size_bytes="$(numfmt --from=iec "$size")"
minimum_bytes=$((20 * 1024 * 1024 * 1024))
maximum_bytes=$((1024 * 1024 * 1024 * 1024))
if ((size_bytes < minimum_bytes || size_bytes > maximum_bytes)); then
    echo "Harness pool size must be between 20G and 1T" >&2
    exit 1
fi

if ! mountpoint -q "$mountpoint" \
    && [[ -d "$mountpoint" ]] \
    && [[ -n "$(find "$mountpoint" -mindepth 1 -maxdepth 1 -print -quit)" ]] \
    && [[ "$migrate_existing" != true ]]; then
    echo "$mountpoint is not empty; rerun with --migrate-existing to preserve it" >&2
    exit 1
fi

created=false
resize=false
if [[ ! -e "$image" ]]; then
    command -v truncate >/dev/null
    command -v mkfs.xfs >/dev/null
    install -d -m 0755 "$(dirname "$image")"
    truncate -s "$size" "$image"
    created=true
fi

if [[ "$created" == true ]]; then
    # Keep the pool mountable on the older XFS kernel used by the current
    # execution host. New xfsprogs enables nrext64/bigtime/inobtcount by
    # default, but older kernels reject that superblock before quota setup.
    mkfs.xfs -f -m bigtime=0,inobtcount=0 -i nrext64=0 "$image"
elif [[ "$(blkid -o value -s TYPE "$image" 2>/dev/null || true)" != "xfs" ]]; then
    echo "$image exists but is not an XFS filesystem" >&2
    exit 1
else
    current_bytes="$(stat -c '%s' "$image")"
    if ((size_bytes > current_bytes)); then
        resize=true
    elif ((size_bytes < current_bytes)); then
        echo "Harness image is already larger than the requested size; leaving it unchanged" >&2
    fi
fi

backup=""
mounted_here=false

rollback() {
    status=$?
    trap - ERR
    if [[ "$mounted_here" == true ]] && mountpoint -q "$mountpoint"; then
        umount "$mountpoint" || true
    fi
    if [[ -n "$backup" && -d "$backup" ]]; then
        rmdir "$mountpoint" 2>/dev/null || true
        mv "$backup" "$mountpoint" || true
    fi
    exit "$status"
}
trap rollback ERR

if ! mountpoint -q "$mountpoint" \
    && [[ -d "$mountpoint" ]] \
    && [[ -n "$(find "$mountpoint" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
    if [[ "$migrate_existing" != true ]]; then
        echo "$mountpoint is not empty; rerun with --migrate-existing to preserve it" >&2
        exit 1
    fi
    backup="${mountpoint}.pre-xfs-$(date -u +%Y%m%dT%H%M%SZ)"
    if [[ -e "$backup" ]]; then
        echo "workspace migration backup already exists: $backup" >&2
        exit 1
    fi
    mv "$mountpoint" "$backup"
fi

install -d -m 0755 "$mountpoint"
if ! mountpoint -q "$mountpoint"; then
    mount -o loop,pquota "$image" "$mountpoint"
    mounted_here=true
fi

if [[ "$(findmnt -n -o FSTYPE "$mountpoint")" != "xfs" ]]; then
    echo "$mountpoint is not mounted as XFS" >&2
    exit 1
fi

options="$(findmnt -n -o OPTIONS "$mountpoint")"
if [[ ",$options," != *,pquota,* && ",$options," != *,prjquota,* ]]; then
    echo "$mountpoint is not mounted with project quotas" >&2
    exit 1
fi

if [[ "$resize" == true ]]; then
    command -v losetup >/dev/null
    command -v xfs_growfs >/dev/null
    current_bytes="$(stat -c '%s' "$image")"
    if ((size_bytes > current_bytes)); then
        # Sparse extension keeps the image on SATA without reserving the full
        # capacity up front. Only the XFS filesystem's allocated blocks use disk.
        truncate -s "$size" "$image"
    fi
    image_loop="$(losetup --associated "$image" --noheadings --output NAME | head -n 1)"
    mount_source="$(findmnt -n -o SOURCE "$mountpoint")"
    if [[ -z "$image_loop" || "$mount_source" != "$image_loop" ]]; then
        echo "$mountpoint is not mounted from $image; refusing to grow another filesystem" >&2
        exit 1
    fi
    losetup --set-capacity "$image_loop"
    xfs_growfs "$mountpoint"
fi

# All durable per-user roots live on this XFS mount.  Terminals assigns one
# project id across the corresponding HOME, DSH state, and workspace leaves.
install -d -m 0700 "$mountpoint/state" "$mountpoint/workspaces" "$mountpoint/homes"

if [[ -n "$backup" ]]; then
    cp -a "$backup/." "$mountpoint/"
    sync -f "$mountpoint"
    diff -qr --no-dereference "$backup" "$mountpoint" >/dev/null
fi

fstab_line="$image $mountpoint xfs loop,pquota,nofail 0 0"
if ! grep -Fqx "$fstab_line" /etc/fstab; then
    printf '%s\n' "$fstab_line" >> /etc/fstab
fi

trap - ERR
echo "$mountpoint"
if [[ -n "$backup" ]]; then
    echo "preserved pre-XFS workspace backup: $backup" >&2
fi
