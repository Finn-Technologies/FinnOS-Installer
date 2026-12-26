#!/bin/bash
# A stand-in for efibootmgr and the firmware behind it. Each entry is a file in
# $EFIVARS holding "<name><tab><device path>", as efibootmgr prints it.
GLOBAL=8be4df61-93ca-11d2-aa0d-00e098032b8c

add_entry() { printf '%s\t%s' "$2" "$3" >"$EFIVARS/Boot$1-$GLOBAL"; }

efibootmgr() {
    local file
    case "$*" in
        '')
            printf 'BootCurrent: 1FFF\nTimeout: 0 seconds\nBootOrder: %s\n' "$(cat "$EFIVARS/order")"
            for file in "$EFIVARS"/Boot*; do
                printf 'Boot%s* %s\n' "$(basename "$file" | cut -c5-8)" "$(cat "$file")"
            done ;;
        '-q -b '*' -B')
            rm -f "$EFIVARS/Boot$3-$GLOBAL"
            tr ',' '\n' <"$EFIVARS/order" | grep -vxF "$3" | paste -sd, >"$EFIVARS/order.new"
            mv "$EFIVARS/order.new" "$EFIVARS/order" ;;
        '-q -o '*) printf '%s\n' "$3" >"$EFIVARS/order" ;;
        *) echo "unexpected: efibootmgr $*" >&2; return 1 ;;
    esac
}
