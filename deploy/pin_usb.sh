#!/bin/bash
# First setup on a dedicated Pi. Default to a read-only preview. No serial I/O.
set -euo pipefail
export LC_ALL=C
shopt -s nullglob
fail() { printf '%s\n' "$1" >&2; exit 1; }
[[ $# == 0 || ($# == 1 && $1 == --apply) ]] || fail 'Use no arguments for preview or --apply to install.'
readonly links=/dev/serial rulefile=/etc/udev/rules.d/99-dgt-ledger.rules config=/etc/dgt-ledger.env

# Accept only an observed stable link to a USB tty which also claims that link.
# The filename becomes both udev rule text and a systemd environment value.
inspect() {
    local props key value aliases='' path='' bus='' serial='' system=''
    vid='' pid=''
    [[ ${1##*/} =~ ^[a-zA-Z0-9._+:@=-]+$ && -L $1 && -c $1 ]] || return 1
    device=$(readlink -e -- "$1") || return 1
    [[ $device =~ ^/dev/tty(USB|ACM)[0-9]+$ ]] || return 1
    props=$(udevadm info --name="$device" --query=property \
        --property=DEVNAME,DEVLINKS,ID_BUS,SUBSYSTEM,ID_VENDOR_ID,ID_MODEL_ID,ID_SERIAL_SHORT) || return 1
    while IFS='=' read -r key value; do
        case $key in
            DEVNAME) path=$value ;;
            DEVLINKS) aliases=$value ;;
            SUBSYSTEM) system=$value ;;
            ID_BUS) bus=$value ;;
            ID_VENDOR_ID) vid=$value ;;
            ID_MODEL_ID) pid=$value ;;
            ID_SERIAL_SHORT) serial=$value ;;
        esac
    done <<< "$props"
    [[ $device == "$path" && $system == tty && $bus == usb && " $aliases " == *" $1 "* ]] || return 1
    [[ $vid =~ ^[[:xdigit:]]{4}$ && $pid =~ ^[[:xdigit:]]{4}$ ]] || return 1
    [[ $1 == "$links"/by-path/* || -n $serial ]] || return 1
    identity="$device $vid:$pid $serial"
}

boards=() identities=()
echo 'One USB device may have several links. USB IDs alone cannot identify the board.'
for name in "$links"/by-{id,path}/*; do
    inspect "$name" || continue
    boards+=("$name")
    identities+=("$identity")
    printf '%s) %s  %s:%s  %s\n' "${#boards[@]}" "$device" "$vid" "$pid" "$name"
done
(( ${#boards[@]} )) || fail 'No usable USB serial link found. Check the host adapter, data cable and driver.'
echo 'Prefer by-id for a unique serial. Otherwise use by-path and reserve that port for the board.'
read -r -p 'Choose the board link number, or press Enter to cancel: ' choice || fail 'Cancelled.'
if [[ ! $choice =~ ^[1-9][0-9]{0,2}$ ]] || (( choice > ${#boards[@]} )); then
    fail 'No link selected.'
fi
board=${boards[choice-1]}
recheck() {
    if ! inspect "$board" || [[ $identity != "${identities[choice-1]}" ]]; then
        fail 'USB device changed. Start again.'
    fi
}
recheck
link=${board#"$links"/}
rule="SUBSYSTEM==\"tty\", SYMLINK==\"serial/$link\", ENV{ID_VENDOR_ID}==\"$vid\", ENV{ID_MODEL_ID}==\"$pid\", GROUP=\"dgt-ledger\", MODE=\"0660\""
printf '\nSelected %s  %s:%s\n%s\nDGT_DEVICE=%s\n' "$device" "$vid" "$pid" "$rule" "$board"
[[ $# == 1 ]] || { echo 'Preview only. No changes.'; exit 0; }

[[ ! -e $config && ! -L $config ]] || fail 'Existing recorder configuration. Stop and inspect it.'
id dgt-ledger >/dev/null || fail 'Install the recorder first.'
echo 'This changes the serial device group to dgt-ledger and reloads USB rules on this Pi.'
read -r -p 'Confirm the DGT board on a dedicated Pi. Type PIN to install: ' confirm || fail 'Cancelled.'
[[ $confirm == PIN ]] || fail 'Cancelled.'

# Link a complete file into place without replacing an existing file or symlink.
# The staging name has no .rules suffix, so udev cannot load it prematurely.
publish() (
    local staging
    staging=$(sudo mktemp -- "$1.XXXXXX")
    [[ ${staging%.*} == "$1" && ${staging##*.} =~ ^[A-Za-z0-9]{6}$ ]] || fail 'Unexpected staging path.'
    trap 'sudo unlink -- "$staging"' EXIT
    printf '%s\n' "$3" | sudo tee -- "$staging" >/dev/null
    sudo chmod "$2" "$staging"
    sudo ln -T -- "$staging" "$1"
)
sudo -v
recheck
if [[ -e $rulefile || -L $rulefile ]]; then
    # A previous try can stop between installing the rule and verifying access.
    if [[ ! -f $rulefile || -L $rulefile || $(stat -c '%u:%g:%a' "$rulefile") != 0:0:644 ]] ||
        ! printf '%s\n' "$rule" | cmp -s - "$rulefile"; then
        fail 'Another USB rule exists. Stop and inspect it.'
    fi
    echo 'Rechecking the identical rule from the previous attempt.'
else
    publish "$rulefile" 0644 "$rule"
fi
sudo udevadm verify "$rulefile" || fail 'Setup stopped. Check the rule and dgt-ledger group.'
sudo udevadm control --reload || fail 'Setup stopped. Could not reload udev rules.'
recheck
sudo udevadm trigger --settle --action=add "$device" || fail 'Setup stopped. Check the device.'
recheck
sudo -u dgt-ledger test -r "$board" || fail 'Setup stopped. The recorder cannot read this port.'
sudo -u dgt-ledger test -w "$board" || fail 'Setup stopped. The recorder cannot write to this port.'
[[ $(stat -Lc '%G:%a' "$board") == dgt-ledger:660 ]] || fail 'Device permissions do not match the rule.'
recheck
publish "$config" 0600 "DGT_DEVICE=$board"
echo 'Board permissions verified'
