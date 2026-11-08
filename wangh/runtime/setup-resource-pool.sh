#!/usr/bin/env bash
set -Eeuo pipefail

# Usage: setup-resource-pool.sh [name] [cpu_cores] [memory_limit] [pids_max]
# Production: setup-resource-pool.sh wanglabai-harness 32 128G 65536
# cgroupfs directories do not survive a reboot; rerun this before Docker starts
# Executors (for example from a systemd oneshot ordered before docker.service).
name="${1:-wanglabai-harness}"
cpu_cores="${2:-32}"
memory_limit="${3:-128G}"
pids_max="${4:-65536}"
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

if [[ ! "$pids_max" =~ ^([0-9]+|max)$ ]]; then
    echo "pids_max must be a positive integer or max" >&2
    exit 1
fi

quota_us="$(awk -v value="$cpu_cores" -v period="$period_us" 'BEGIN { printf "%.0f", value * period }')"
memory_bytes="$(numfmt --from=iec "$memory_limit")"

if [[ -f /sys/fs/cgroup/cgroup.controllers ]]; then
    parent=/sys/fs/cgroup
    group="$parent/$name"
    mkdir -p "$group"
    for controller in cpu memory pids; do
        if grep -qw "$controller" "$parent/cgroup.controllers"; then
            echo "+$controller" > "$parent/cgroup.subtree_control" 2>/dev/null || true
        fi
    done
    echo "$quota_us $period_us" > "$group/cpu.max"
    echo "$memory_bytes" > "$group/memory.max"
    if [[ -w "$group/memory.swap.max" ]]; then
        echo 0 > "$group/memory.swap.max"
    fi
    if [[ -w "$group/pids.max" ]]; then
        echo "$pids_max" > "$group/pids.max"
    fi
    for controller in cpu memory pids; do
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
                group="$mountpoint/$name"
                # use_hierarchy cannot change once children exist; only set it
                # when it is off, and fail loudly if the kernel refuses.
                if [[ -w "$group/memory.use_hierarchy" && "$(<"$group/memory.use_hierarchy")" != 1 ]]; then
                    echo 1 > "$group/memory.use_hierarchy"
                fi
                if [[ -w "$group/memory.memsw.limit_in_bytes" ]]; then
                    # memsw must stay >= memory: lower memsw first when shrinking,
                    # raise memory first when growing.
                    if ! { echo "$memory_bytes" > "$group/memory.memsw.limit_in_bytes"; } 2>/dev/null; then
                        echo "$memory_bytes" > "$group/memory.limit_in_bytes"
                        echo "$memory_bytes" > "$group/memory.memsw.limit_in_bytes"
                    fi
                fi
                echo "$memory_bytes" > "$group/memory.limit_in_bytes"
                found_memory=true
                ;;
            *,pids,*)
                mkdir -p "$mountpoint/$name"
                echo "$pids_max" > "$mountpoint/$name/pids.max"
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

echo "cpu=${cpu_cores} memory=${memory_bytes} pids=${pids_max}" >&2
echo "/$name"
