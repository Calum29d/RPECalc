#!/bin/bash
# Lets the Pi make its own Wi-Fi network, "RPECalc", for places like the gym.
#
# At start-up the Pi joins a network it knows if one is in range. If not, it
# starts its own, and the dashboard is at http://10.42.0.1:5000
#
# Run on the Pi:  sudo bash own-wifi.sh
# Run it again to change the password.
set -euo pipefail

NAME="RPECalc"
TEST_SECONDS=240
LOG=/var/log/rpecalc-own-wifi.log

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this with sudo." >&2
    exit 1
fi

while true; do
    read -rsp "Choose a password for the Pi's own Wi-Fi (8 to 63 characters): " password; echo
    if [ "${#password}" -lt 8 ] || [ "${#password}" -gt 63 ]; then
        echo "It needs to be 8 to 63 characters."
        continue
    fi
    read -rsp "Type it again: " again; echo
    [ "$password" = "$again" ] && break
    echo "Those didn't match."
done

if nmcli -t -f NAME connection show | grep -qx "$NAME"; then
    nmcli connection delete id "$NAME" >/dev/null
fi

# The low priority makes this the last choice: known networks are tried first.
# "shared" makes the Pi hand out addresses to the phones that join it.
nmcli connection add type wifi con-name "$NAME" ifname wlan0 ssid "$NAME" \
    802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
    wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp \
    wifi-sec.group ccmp wifi-sec.pmf disable wifi-sec.psk "$password" \
    ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
    connection.autoconnect yes connection.autoconnect-priority -10 >/dev/null
echo "Saved."

# Try it now, then go back to the current network. This runs on its own because
# switching network cuts off the connection this script was started from.
current=$(nmcli -g GENERAL.CON-UUID device show wlan0)
if [ -z "$current" ]; then
    echo "The Pi isn't on a Wi-Fi network, so there's nothing to go back to. Skipping the test."
    exit 0
fi
systemd-run --quiet --collect --on-active=5 /bin/bash -c "
    exec >$LOG 2>&1
    date
    nmcli connection up id '$NAME'
    sleep $TEST_SECONDS
    echo 'phones that joined:'; ip neigh show dev wlan0
    for i in 1 2 3 4 5; do nmcli connection up uuid '$current' && break; sleep 10; done
    date
    journalctl -u NetworkManager -u wpa_supplicant --since '-6 min' --no-pager"

echo
echo "In a few seconds the Pi switches to its own Wi-Fi for $((TEST_SECONDS / 60)) minutes, then goes back."
echo "On your phone: join \"$NAME\", then open http://10.42.0.1:5000"
