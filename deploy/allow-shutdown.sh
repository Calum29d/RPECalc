#!/bin/sh
# One-time setup on the Pi: lets the dashboard's Shut down button power the Pi
# off without a password.
#
# Run it from the project folder:
#
#     sudo sh deploy/allow-shutdown.sh
#
# It allows exactly one command, "/usr/sbin/shutdown -h now", for your user.
# Nothing else (reboot, other sudo commands) becomes password-free.

set -eu

if [ "$(id -u)" -ne 0 ] || [ -z "${SUDO_USER:-}" ]; then
    echo "Run this with sudo, as your normal user:  sudo sh deploy/allow-shutdown.sh" >&2
    exit 1
fi

RULE_FILE=/etc/sudoers.d/rpecalc-shutdown
TMP_FILE=$(mktemp)
trap 'rm -f "$TMP_FILE"' EXIT

echo "$SUDO_USER ALL=(root) NOPASSWD: /usr/sbin/shutdown -h now" > "$TMP_FILE"

# Check the rule before installing it, so a mistake can never break sudo.
if ! visudo -cf "$TMP_FILE" >/dev/null; then
    echo "The rule didn't pass visudo's check, so nothing was installed." >&2
    exit 1
fi

install -m 440 -o root -g root "$TMP_FILE" "$RULE_FILE"
echo "Installed $RULE_FILE:"
cat "$RULE_FILE"
echo "The dashboard's Shut down button can now power off the Pi."
