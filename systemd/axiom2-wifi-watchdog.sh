#!/bin/bash
# AXIOM WiFi watchdog (device 2) - mirrors device 1's fix: the brcmfmac
# WiFi chip on this hardware intermittently drops the radio link, and
# separately the DNS resolver intermittently stops resolving names even
# when the link itself is fine. This checks REAL DNS RESOLUTION (not just
# socket connectivity to a DNS server's port, which can succeed even when
# resolution itself is broken) and escalates: NetworkManager restart first,
# then a full brcmfmac driver reload if that alone doesn't recover it.
LOG=/home/pi/wifi_watchdog.log
CHECK_INTERVAL=30

check_net() {
    python3 -c "
import socket
try:
    socket.gethostbyname('www.devnodetechnologies.site')
    exit(0)
except Exception:
    exit(1)
"
}

while true; do
    sleep $CHECK_INTERVAL
    if ! check_net; then
        echo "$(date): DNS resolution failed, restarting NetworkManager" >> $LOG
        sudo systemctl restart NetworkManager
        sleep 8
        if ! check_net; then
            echo "$(date): still failing, reloading brcmfmac driver" >> $LOG
            sudo systemctl stop wpa_supplicant 2>/dev/null
            sudo rmmod brcmfmac 2>/dev/null
            sleep 2
            sudo modprobe brcmfmac
            sleep 3
            sudo ip link set wlan0 up 2>/dev/null
            sudo systemctl restart NetworkManager
        fi
    fi
done
