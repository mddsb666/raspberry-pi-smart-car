#!/bin/sh
set -eu

task_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
bind_ip=$(ip -4 -o addr show dev wlan0 scope global | awk 'NR == 1 {split($4, a, "/"); print a[1]}')
if [ -z "$bind_ip" ]; then
    printf '%s\n' '树莓派尚未通过 wlan0 获得 IPv4 地址。' >&2
    exit 1
fi

exec python3 "$task_dir/server.py" --bind "$bind_ip" --port 8001 \
    --pan-channel 13 --tilt-channel 14 --pan-center 80 --tilt-center 10 \
    --reverse-pan --reverse-tilt "$@"
