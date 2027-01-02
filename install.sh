#!/bin/sh
# Install SIA for you alone, from the folder this file is in. It uses no sudo and no network.
#
#   sh install.sh            copy SIA to ~/.local/share/sia, and put the command `sia` in ~/.local/bin
#   sh install.sh --remove   take both away again
#
# To update, run it from a newer copy. It changes nothing until that copy is whole and has started. It never touches an
# SIA home, and it stops when something it did not make is in its way.
set -eu
unset CDPATH

say() { printf '%s\n' "$@"; }
stop() { say "Nothing was changed. $1" >&2; exit 1; }

home=$(cd "${HOME:?}" && pwd -P) || stop "HOME does not name your folder."  # one name for it, however HOME is written
app=$home/.local/share/sia
bin=$home/.local/bin
work=$home/.local/share/.sia-installing
ours=.made-by-the-sia-installer  # a file in the app: a folder without it is not touched
mark='# added by the SIA installer'
line='export PATH="$HOME/.local/bin:$PATH"'
theirs="is there already, and this installer did not make it. Move it away first."

only_ours() {
    if [ -L "$app" ] || { [ -e "$app" ] && [ ! -f "$app/$ours" ]; }; then stop "$app $theirs"; fi
    [ ! -e "$app" ] || [ -w "$app" ] || stop "$app cannot be written."
    inside=$(find "$app" -path '*/kernel/config.json' 2> /dev/null || :)
    [ ! "$inside" ] || stop "An SIA home is inside $app: $inside. Move that home away first."
    if [ -L "$bin/sia" ] || [ -e "$bin/sia" ]; then
        [ "$(readlink "$bin/sia")" = "$app/bin/sia" ] || stop "$bin/sia $theirs"
    fi
}

# One run at a time has the work folder. The new copy is made there, and the old one deleted there: the app itself is only
# ever renamed. The system holds the lock until the last process of a run has ended, so a killed run leaves none behind.
lock() {
    python3 -I -c '' || stop "SIA needs Python 3.10 or newer as python3."
    mkdir -p "$work" || stop "$work cannot be made."
    there=$(ls -A "$work") || stop "$work cannot be read."
    [ -z "$there" ] || say "$there" | grep -qx lock || stop "$work $theirs"
    command exec 9>> "$work/lock" || stop "$work/lock cannot be opened."
    python3 -I -c 'import fcntl, os, sys
fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
sys.exit(not os.path.samestat(os.fstat(9), os.stat(sys.argv[1])))  # a run that ends deletes the lock it held' \
        "$work/lock" 2> /dev/null || stop "Another install or removal of SIA is running, or $work/lock cannot be locked."
    trap 'settle && rm -f "$work/lock" && rmdir "$work" 2> /dev/null || :' EXIT
    trap 'exit 130' HUP INT TERM
    settle
}

settle() {  # at both ends of a run: at the start it is for one that was killed
    [ -e "$app" ] || [ ! -e "$work/old" ] || mv "$work/old" "$app" || return 1
    for rest in "$work/new" "$work/old" "$work/gone"; do
        if [ -e "$rest" ] && ! rm -rf "$rest" 2> /dev/null; then
            kept=$(mktemp -d "$home/.local/share/sia-not-deleted.XXXXXX") && mv "$rest" "$kept" || return 1
            say "Some files of an old copy could not be deleted. They are in $kept: delete them yourself."
        fi
    done
}

version() {  # such as SIA 0.2.0+0a73f44e, of that copy and not of the Kernel in an SIA_HOME
    said=$(SIA_HOME= PYTHONDONTWRITEBYTECODE=1 "$1/bin/sia" --version) && say "${said%% (*}"
}

install() {
    from=$(cd "$(dirname "$0")" && pwd -P)
    [ -f "$from/install.sh" ] && [ -f "$from/kernel/archived/commit" ] ||
        stop "SIA is not in $from. Run install.sh as a file, in the folder it came in."
    lock
    mkdir -p "$bin" && [ -w "$bin" ] || stop "$bin cannot be written."
    mkdir "$work/new"
    if [ -e "$from/.git" ]; then
        git -C "$from" archive HEAD | tar xf - -C "$work/new"  # a clone: its last commit
    else
        cp -R "$from/." "$work/new"
    fi || stop "SIA could not be copied to $work."
    : > "$work/new/$ours"
    now=$(version "$work/new") || stop "The new copy does not start. What it says is above."

    was=
    [ ! -e "$app" ] || was=$(version "$app") || was="a copy that did not start"
    trap '' HUP INT TERM  # from here to the end in one go
    { [ ! "$was" ] || mv "$app" "$work/old"; } && mv "$work/new" "$app" ||
        { settle; stop "The new copy could not be put in place."; }
    [ -L "$bin/sia" ] || ln -s "$app/bin/sia" "$bin/sia"

    if [ "$was" = "$now" ]; then
        say "$now was installed already. It is in $app."
    elif [ "$was" ]; then
        say "Updated $was to $now, in $app." \
            "A home that has done work keeps its Kernel. To move it to this one: sia --home <home> switch-kernel"
    else
        say "Installed $now in $app. The command is $bin/sia."
    fi
    on_path
    say "Try it: sia demo" "Undo it: sh ~/.local/share/sia/install.sh --remove"
}

on_path() {
    case ":$PATH:" in
        *":$bin:"* | *":${HOME%/}/.local/bin:"*)
            first=$(command -v sia)
            [ "$first" -ef "$bin/sia" ] || say "Another program comes first when you type sia: $first"
            return ;;
    esac
    case ${SHELL:-} in
        */zsh) file=${ZDOTDIR:-$HOME}/.zshrc ;;
        */bash) file=$HOME/.bashrc
            if [ "$(uname)" = Darwin ]; then  # its terminals read the first of these that is there
                for file in "$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile"; do
                    [ ! -e "$file" ] || break
                done
            fi ;;
        *) say "Put $bin on your PATH, so that your shell finds sia."; return ;;
    esac
    if grep -qs "$mark" "$file"; then :
    elif { [ -z "$(tail -c 1 "$file")" ] || echo; say "$line  $mark"; } 2> /dev/null >> "$file"; then
        say "Added a line to $file: a new terminal knows sia."
    else
        say "Could not write to $file. Add this line to it yourself: $line  $mark"
    fi
    say "In this terminal, type this first: $line"
}

its_home() {  # the home that this job of SIA works in, as one word for a shell
    sed -n -e '/^WorkingDirectory=/{s/^WorkingDirectory=//;s/%%/%/g;p;}' \
        -e '/<key>WorkingDirectory</{n;s/.*<string>\(.*\)<\/string>.*/\1/;s/&lt;/</g;s/&gt;/>/g;s/&amp;/\&/g;p;}' "$1" |
        sed "s/'/'\\\\''/g;s/^/'/;s/\$/'/"
}

remove() {
    [ -e "$app" ] || [ -L "$bin/sia" ] || [ -e "$work" ] || stop "There is no installed SIA to remove."
    jobs=$(grep -ls '/\.local/share/sia/bin/sia' "$home"/Library/LaunchAgents/sia.serve.*.plist \
        "$home"/.config/systemd/user/sia-serve-*.service) || :  # not all of $app: they write some characters another way
    [ ! "$jobs" ] || stop "A service still starts this SIA: $jobs. Take it away first, then run this again:$(
        say "$jobs" | while IFS= read -r job; do printf '\n  sia --home %s service uninstall' "$(its_home "$job")"; done)"
    lock
    trap '' HUP INT TERM
    rm -f "$bin/sia"
    for file in "${ZDOTDIR:-$HOME}/.zshrc" "$HOME/.bashrc" "$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile"; do
        grep -qs "$mark" "$file" || continue
        if [ "$(ls -A "$bin")" ]; then
            say "Kept the line in $file that puts $bin on your PATH: other programs are there."
        elif ! grep -qxF "$line  $mark" "$file"; then
            say "Kept a line in $file that somebody changed. Look for: $mark"
        elif rest=$(mktemp) && mine="$line  $mark" LC_ALL=C awk '$0 != ENVIRON["mine"]' "$file" > "$rest" &&
            cat "$rest" > "$file"; then  # keeps the file itself, which can be a link
            rm "$rest"
            say "Took the line out of $file."
        else
            say "Could not write to $file. What it should hold now is in $rest"
        fi
    done
    [ ! -e "$app" ] || mv "$app" "$work/gone"  # last, so that until then this same command can go on
    say "Removed $app and $bin/sia. Your SIA homes, such as ~/sia-home, are still there."
    left=$(ls -d "$home/.sia-open" "$home/.sia-console" "$home/Applications/SIA.app" \
        "${XDG_DATA_HOME:-$home/.local/share}/applications/sia.desktop" 2> /dev/null) || :
    [ ! "$left" ] || say "SIA's page is still there too. Delete this as well, unless you have another SIA:" "$left"
}

only_ours
case ${1:-} in
    '') install ;;
    --remove) remove ;;
    *) stop "Write: sh install.sh [--remove]" ;;
esac
exit
