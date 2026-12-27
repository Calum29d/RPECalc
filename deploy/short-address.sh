#!/bin/bash
# Lets you open the dashboard at http://rpecalc.local, without ":5000".
#
# Browsers use port 80 when an address has no port. Only root may listen there,
# so systemd listens on port 80 and passes everything on to the dashboard,
# which carries on running as a normal user on port 5000.
#
# Run on the Pi:  sudo bash short-address.sh
set -euo pipefail

UNITS=${UNITS:-/etc/systemd/system}
DNS=${DNS:-/etc/NetworkManager/dnsmasq-shared.d}

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this with sudo." >&2
    exit 1
fi

cat > "$UNITS/rpecalc-web.socket" <<'EOF'
[Unit]
Description=RPECalc dashboard on port 80

[Socket]
ListenStream=80

[Install]
WantedBy=sockets.target
EOF

cat > "$UNITS/rpecalc-web.service" <<'EOF'
[Unit]
Description=Pass port 80 on to the RPECalc dashboard
Requires=rpecalc-web.socket
After=rpecalc-web.socket

[Service]
ExecStart=/usr/lib/systemd/systemd-socket-proxyd 127.0.0.1:5000
DynamicUser=yes
EOF

# iPhones find rpecalc.local by themselves. This also answers phones that don't,
# when they are on the Pi's own Wi-Fi. It applies the next time that Wi-Fi starts.
echo 'address=/rpecalc.local/10.42.0.1' > "$DNS/rpecalc.conf"

systemctl daemon-reload
systemctl enable --now rpecalc-web.socket

if curl -fsS -m 20 -o /dev/null http://127.0.0.1/; then
    echo "Done. Open http://rpecalc.local"
else
    echo "Port 80 isn't answering yet. http://rpecalc.local:5000 still works."
    exit 1
fi
