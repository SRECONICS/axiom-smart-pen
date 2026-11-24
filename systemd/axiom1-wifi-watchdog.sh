#!/bin/bash
# AXIOM WiFi/DNS Watchdog - auto-recovers connectivity loss on the NanoPi pen.
# Root causes seen in the field:
#   1. DNS stub resolver (127.0.1.1 via NetworkManager) stops responding
#      -> fixed by restarting NetworkManager (fast, no driver reload needed)
#   2. brcmfmac WiFi driver crashes (-110 ETIMEDOUT)
#      -> fixed by rmmod/modprobe brcmfmac + restart networking
# No `curl` dependency (not installed on this image) - uses python3 urllib,
# which is always available alongside the main pen script's own dependency.
#
# Runs as a systemd service, checks connectivity every 20s. Escalates from
# cheap fix -> expensive fix -> re-registers IP with backend once recovered.

LOGFILE="/home/pi/wifi_watchdog.log"
FAIL_COUNT=0
MAX_FAILS=2
CHECK_INTERVAL=20
BACKEND="https://www.devnodetechnologies.site"

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') $1" >> "$LOGFILE"
}

check_connectivity() {
    python3 -c "
import urllib.request
try:
    urllib.request.urlopen('$BACKEND/health', timeout=5)
    exit(0)
except Exception:
    exit(1)
" 2>>"$LOGFILE"
    return $?
}

register_ip() {
    IP=$(hostname -I | awk '{print $1}')
    if [ -n "$IP" ]; then
        python3 -c "
import urllib.request, json
try:
    req = urllib.request.Request('$BACKEND/pen/update-ip',
        data=json.dumps({'ip': '$IP'}).encode(),
        headers={'Content-Type': 'application/json'}, method='POST')
    urllib.request.urlopen(req, timeout=5)
    print('registered $IP')
except Exception as e:
    print('register failed:', e)
" >> "$LOGFILE" 2>&1
    fi
}

recover_dns() {
    log "RECOVERY (tier 1): Restarting NetworkManager (DNS stub fix)"
    sudo systemctl restart NetworkManager 2>>"$LOGFILE"
    sleep 5
}

recover_wifi_driver() {
    log "RECOVERY (tier 2): Reloading brcmfmac driver"
    sudo systemctl stop wpa_supplicant 2>>"$LOGFILE"
    sudo ip link set wlan0 down 2>>"$LOGFILE"
    sudo rmmod brcmfmac 2>>"$LOGFILE"
    sleep 2
    sudo modprobe brcmfmac 2>>"$LOGFILE"
    sleep 3
    sudo ip link set wlan0 up 2>>"$LOGFILE"
    sudo systemctl restart NetworkManager 2>>"$LOGFILE"
    sleep 8
}

log "Watchdog started"

while true; do
    if check_connectivity; then
        FAIL_COUNT=0
    else
        FAIL_COUNT=$((FAIL_COUNT + 1))
        log "Connectivity check failed ($FAIL_COUNT/$MAX_FAILS)"
        if [ "$FAIL_COUNT" -ge "$MAX_FAILS" ]; then
            recover_dns
            if check_connectivity; then
                log "RECOVERY: Fixed by NetworkManager restart (tier 1)"
            else
                recover_wifi_driver
                log "RECOVERY: Attempted full driver reload (tier 2)"
            fi
            register_ip
            FAIL_COUNT=0
        fi
    fi
    sleep "$CHECK_INTERVAL"
done
