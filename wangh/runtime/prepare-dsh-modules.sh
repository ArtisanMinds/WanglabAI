#!/usr/bin/env bash
set -Eeuo pipefail

# pnpm deploy keeps the complete DSH workspace closure in .pnpm, while the
# shipped profile may reference optional first-party plugins that are not in
# the CLI package's declared dependency closure. DSH owns the normal links;
# this adapter seeds the profile fallback for both upstream and WangH packages.
DSH_INSTALL_ROOT="${DSH_INSTALL_ROOT:-/opt/dsh-runtime}"
DSH_HOME="${DSH_HOME:-${HOME:-/home/user}/.wangh}"
shopt -s nullglob

for package_scope in deepseek-ai wanglab-ai; do
    fallback_root="$DSH_HOME/profiles/node_modules/@$package_scope"
    mkdir -p "$fallback_root"
    for package_dir in "$DSH_INSTALL_ROOT"/node_modules/.pnpm/@${package_scope}+*/node_modules/@${package_scope}/*; do
        [[ -f "$package_dir/package.json" ]] || continue
        package_name="${package_dir##*/}"
        link="$fallback_root/$package_name"

        if [[ -L "$link" ]]; then
            [[ "$(readlink "$link")" == "$package_dir" ]] && continue
            rm -f "$link"
        elif [[ -e "$link" ]]; then
            # A profile-local installation takes precedence and must not be
            # replaced or deleted by the system fallback.
            continue
        fi

        ln -s "$package_dir" "$link"
    done
done
