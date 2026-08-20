#!/usr/bin/env bash
set -Eeuo pipefail

name="${1:-wanglabai-harness}"
cpu_cores="${2:-8}"
memory_limit="${3:-16G}"
period_us=100000

if ((EUID != 0)); then
    echo "setup-resource-pool.sh must run as root" >&2
    exit 1
fi
if [[ ! "$name" =~ ^[a-zA-Z0-9_.-]+$ ]]; then
    echo "invalid cgroup name: $name" >&2
    exit 1
fi
if ! awk -v value="$cpu_cores" 'BEGIN { exit !(value > 0) }'; then
    echo "cpu cores must be greater than zero" >&2
    exit 1
fi

quota_us="$(awk -v value="$cpu_cores" -v period="$period_us" 'BEGIN { printf "%.0f", value * period }')"
memory_bytes="$(numfmt --from=iec "$memory_limit")"

if [[ -f /sys/fs/cgroup/cgroup.controllers ]]; then
    parent=/sys/fs/cgroup
    group="$parent/$name"
    mkdir -p "$group"
    for controller in cpu memory; do
        if grep -qw "$controller" "$parent/cgroup.controllers"; then
            echo "+$controller" > "$parent/cgroup.subtree_control" 2>/dev/null || true
        fi
    done
    echo "$quota_us $period_us" > "$group/cpu.max"
    echo "$memory_bytes" > "$group/memory.max"
    if [[ -w "$group/memory.swap.max" ]]; then
        echo 0 > "$group/memory.swap.max"
    fi
    for controller in cpu memory; do
        if grep -qw "$controller" "$group/cgroup.controllers"; then
            echo "+$controller" > "$group/cgroup.subtree_control"
        fi
    done
else
    found_cpu=false
    found_memory=false
    while read -r mountpoint options; do
        case ",$options," in
            *,cpu,*)
                mkdir -p "$mountpoint/$name"
                echo "$period_us" > "$mountpoint/$name/cpu.cfs_period_us"
                echo "$quota_us" > "$mountpoint/$name/cpu.cfs_quota_us"
                found_cpu=true
                ;;
            *,memory,*)
                mkdir -p "$mountpoint/$name"
                echo "$memory_bytes" > "$mountpoint/$name/memory.limit_in_bytes"
                if [[ -w "$mountpoint/$name/memory.memsw.limit_in_bytes" ]]; then
                    echo "$memory_bytes" > "$mountpoint/$name/memory.memsw.limit_in_bytes"
                fi
                if [[ -w "$mountpoint/$name/memory.use_hierarchy" ]]; then
                    echo 1 > "$mountpoint/$name/memory.use_hierarchy"
                fi
                found_memory=true
                ;;
            *,cpuset,*)
                mkdir -p "$mountpoint/$name"
                for field in cpuset.cpus cpuset.mems; do
                    if [[ ! -s "$mountpoint/$name/$field" ]]; then
                        value="$(<"$mountpoint/$field")"
                        [[ -n "$value" ]] && echo "$value" > "$mountpoint/$name/$field"
                    fi
                done
                ;;
        esac
    done < <(findmnt -rn -t cgroup -o TARGET,OPTIONS)

    if [[ "$found_cpu" != true || "$found_memory" != true ]]; then
        echo "cpu or memory cgroup controller is unavailable" >&2
        exit 1
    fi
fi

echo "/$name"
