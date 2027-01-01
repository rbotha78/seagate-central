#!/bin/sh

seagate_configure_stock_swap() {
    local info uuid type i sec found
    info=$(block info /dev/sda6 2>/dev/null)
    type=$(printf '%s\n' "$info" | awk '{for (i=1; i<=NF; i++) if ($i ~ /^TYPE="/) {gsub(/"/, "", $i); print substr($i, 6); exit}}')
    uuid=$(printf '%s\n' "$info" | awk '{for (i=1; i<=NF; i++) if ($i ~ /^UUID="/) {gsub(/"/, "", $i); print substr($i, 6); exit}}')
    if [ "$type" != swap ]; then
        logger -t seagate-central "No swap filesystem found on /dev/sda6; leaving swap disabled"
        return 0
    fi
    case "$uuid" in
        ''|*[!0-9A-Fa-f-]*|-*|*-|*--*)
            logger -t seagate-central "Invalid swap UUID on /dev/sda6; leaving swap disabled"
            return 0 ;;
    esac

    i=0
    found=
    while uci -q get "fstab.@swap[$i]" >/dev/null 2>&1; do
        sec="fstab.@swap[$i]"
        if [ "$(uci -q get "$sec.uuid")" = "$uuid" ] ||
           [ "$(uci -q get "$sec.device")" = /dev/sda6 ]; then
            found=$sec
            break
        fi
        i=$((i+1))
    done
    if [ -z "$found" ]; then
        found=fstab.seagate_swap
        uci -q get "$found" >/dev/null 2>&1 && return 1
        uci -q set "$found=swap" || return 1
    fi
    uci -q set "$found.uuid=$uuid" || return 1
    if uci -q get "$found.device" >/dev/null 2>&1; then
        uci -q delete "$found.device" || return 1
    fi
    uci -q set "$found.enabled=1"
}
