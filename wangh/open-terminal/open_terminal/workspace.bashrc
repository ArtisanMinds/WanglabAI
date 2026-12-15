_wangh_terminal_root=$PWD
_wangh_terminal_private_dirs=$WANGLAB_TERMINAL_WORKSPACE/.wangh/chats
unset WANGLAB_TERMINAL_WORKSPACE

if [[ -r ~/.bashrc ]]; then
    source ~/.bashrc
fi

_wangh_terminal_prompt() {
    local previous_status=$? path=$PWD private_path

    if [[ $path == "$_wangh_terminal_root" || $path == "$_wangh_terminal_root/"* ]]; then
        path="~${path#"$_wangh_terminal_root"}"
    else
        if [[ $path == "$_wangh_terminal_private_dirs/"* ]]; then
            private_path=${path#"$_wangh_terminal_private_dirs/"}
            path="$_wangh_terminal_private_dirs/…"
            if [[ $private_path == */* ]]; then
                path+=/${private_path#*/}
            fi
        fi
        if [[ $path == "$HOME" || $path == "$HOME/"* ]]; then
            path="~${path#"$HOME"}"
        fi
    fi

    if [[ $path == *[[:cntrl:]]* ]]; then
        printf -v path '%q' "$path"
    fi
    # Expand directory text as data, including characters meaningful to Bash.
    _wangh_terminal_display_pwd=$path
    PS1='${_wangh_terminal_display_pwd} \$ '
    return "$previous_status"
}

shopt -s promptvars
PROMPT_COMMAND[0]=${PROMPT_COMMAND[0]:+${PROMPT_COMMAND[0]}$'\n'}_wangh_terminal_prompt
