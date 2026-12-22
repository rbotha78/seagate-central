#!/bin/sh

seagate_data_device() {
    local path name device=
    for path in /sys/class/block/dm-*/dm/name; do
        [ -r "$path" ] || continue
        read -r name < "$path" || return 1
        [ "$name" = "vg1-lv1" ] || continue
        [ -z "$device" ] || return 1
        name=${path%/dm/name}
        name=${name##*/}
        [ -b "/dev/$name" ] || return 1
        device="/dev/$name"
    done
    [ -n "$device" ] || return 1
    printf '%s\n' "$device"
}
