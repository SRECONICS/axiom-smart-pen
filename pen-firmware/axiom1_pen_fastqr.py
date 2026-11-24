#!/usr/bin/env python3
"""
AXIOM Smart Pen - Fast QR Scanner (No OCR, No OpenCV)
======================================================
NOTE: This NanoPi runs Python 3.5.2 - NO f-strings, NO `X | Y` union type
hints (PEP 604, Python 3.10+). Use .format() / % and plain docstrings only.

NOTE 2: OpenCV wheels from piwheels pull in an unbounded chain of missing
system libs on this old OS image (libjpeg62, libwebp6, libpng16,
gstreamer, ffmpeg's libavcodec57...) that are a pain to satisfy. This
script avoids cv2 entirely: captures JPEG frames via `fswebcam`
(already installed on this image) and decodes QR codes straight from the
JPEG file using PIL (python3-pil, apt-installed, zero extra deps) fed
into pyzbar. Much smaller footprint, fully working on this device.

Hardware:
  - Scan button   -> GPIO pin (default: event0 or gpio sysfs)
  - Camera        -> /dev/video1 (openaicam USB camera; /dev/video0 is the
                      unused CSI header - DO NOT use index 0)
  - Speaker       -> 3.5mm jack via PAM8403 amp
  - Capture LED   -> Red LED on GPIO14 (physical pin 14, silkscreen "CLK")
                      flashes briefly on every capture attempt (camera/scan
                      heartbeat), independent of whether a QR was found.
  - Success LED   -> Green LED on GPIO10 (Pin 19), lights for 1.5s on a
                      successful label fetch + audio playback.

Flow on scan:
  1. Capture image from camera via fswebcam -> JPEG file
  2. Decode QR code locally (PIL + pyzbar) -> label_id
  3. GET /labels/<label_id> -> audio_url + text
  4. Download + play MP3 via speaker
  5. Blink LED: green=ok, red=capture indicator

Dependencies (install on NanoPi):
  pip3 install requests pyzbar
  apt install python3-pil fswebcam mpg123

Config: edit BACKEND_URL, CAMERA_INDEX, GPIO pins below.
"""

import os
import sys
import time
import io
import subprocess
import threading
import requests
import base64

# --- Config -------------------------------------------------------------

BACKEND_URL       = "https://devnodetechnologies.site"   # Production backend
CAMERA_INDEX      = 1                                     # /dev/video1 (openaicam USB camera - video0 is the unused CSI port)
LED_GREEN_PIN     = 10                                    # Green LED GPIO10 (Pin 19) - success
LED_RED_PIN       = 14                                    # Red LED GPIO14 (Pin 14, silkscreen "CLK") - capture indicator
AUDIO_PLAYER      = "mpg123"                              # or "ffplay", "mplayer"
AUDIO_DEVICE      = "hw:2,0"                              # USB audio card (adjust if needed)
VOLUME_STEP       = 10
VOLUME_MIN        = 10
VOLUME_MAX        = 100
SCAN_COOLDOWN     = 15                                    # seconds before same label replays
SCAN_INTERVAL     = 3                                     # seconds between scan attempts
QR_RETRY_ATTEMPTS = 3                                     # retries for QR decode
QR_RETRY_DELAY    = 0.2                                   # seconds between retries
HEARTBEAT_INTERVAL = 30                                   # seconds between heartbeats
CAPTURE_TMP       = "/tmp/axiom_cap.jpg"

# --- GPIO Setup -----------------------------------------------------------

try:
    import RPi.GPIO as GPIO
    GPIO.setmode(GPIO.BCM)
    GPIO.setup(LED_GREEN_PIN, GPIO.OUT, initial=GPIO.LOW)
    GPIO.setup(LED_RED_PIN,   GPIO.OUT, initial=GPIO.LOW)
    HAS_GPIO = True
except ImportError:
    print("[WARN] RPi.GPIO not found - LEDs disabled")
    HAS_GPIO = False

# --- QR Decoder (pyzbar + PIL, no OpenCV) ----------------------------------

try:
    from pyzbar import pyzbar
    HAS_PYZBAR = True
except ImportError:
    print("[WARN] pyzbar not installed - QR decoding disabled")
    HAS_PYZBAR = False

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    print("[WARN] PIL not installed - QR decoding disabled")
    HAS_PIL = False


def decode_qr(jpeg_path):
    """
    Decode QR code from a JPEG file on disk using PIL + pyzbar.
    Returns label_id string like 'AX-10101' or None.
    """
    if not (HAS_PYZBAR and HAS_PIL):
        return None
    try:
        img = Image.open(jpeg_path).convert("L")  # grayscale
        decoded = pyzbar.decode(img)
        for d in decoded:
            data = d.data.decode("utf-8").strip()
            if data:
                return data
    except Exception as e:
        print("[QR] Decode error: {0}".format(e))
    return None


def capture_image():
    """Capture one frame from camera via fswebcam, return the JPEG file path.
    -S 3 skips 3 warm-up frames first so the sensor's auto-exposure/focus has
    settled before the frame we actually keep is grabbed - without this, a
    freshly-presented page (just swapped in) is often captured blurry/dark."""
    device = "/dev/video{0}".format(CAMERA_INDEX)
    subprocess.run(
        ["fswebcam", "-d", device, "-r", "1280x720", "-S", "3", "--no-banner", "--jpeg", "85", CAPTURE_TMP],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10
    )
    return CAPTURE_TMP


# --- Backend Communication ---------------------------------------------------


def fetch_label(label_id):
    """GET /labels/<label_id> -> {text, audio_url, book_title, ...}.
    Retries on the intermittent DNS stub resolver failure seen on this
    device (same root cause as the audio download issue) - without this,
    a scan can succeed (QR decoded fine) but still silently fail here,
    looking from the outside like "nothing happened" on that scan."""
    url = "{0}/labels/{1}".format(BACKEND_URL, label_id)
    last_err = None
    for attempt in range(3):
        try:
            resp = requests.get(url, timeout=10)
            data = resp.json()
            if not data.get("success"):
                raise RuntimeError(data.get("error", "Label not found"))
            return data["label"]
        except Exception as e:
            last_err = e
            if attempt == 1:
                _fix_dns()
            elif attempt == 0:
                time.sleep(1.0)
    raise last_err


def register_ip():
    """Register this pen's IP with backend on boot. Retries on the DNS
    stub resolver flake (same recurring issue as elsewhere in this file) -
    right after boot the clock may also not be NTP-synced yet, which can
    cause a transient SSL cert verify failure on the very first attempt;
    both self-heal within a couple retries."""
    for attempt in range(3):
        try:
            import socket as _sock
            s = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            my_ip = s.getsockname()[0]
            s.close()
            r = requests.post("{0}/pen/update-ip".format(BACKEND_URL),
                              json={"ip": my_ip}, timeout=5)
            print("[boot] Registered IP {0} -> {1}".format(my_ip, r.status_code))
            return
        except Exception as e:
            print("[boot] IP registration attempt {0} failed: {1}".format(attempt + 1, e))
            if attempt == 1:
                _fix_dns()
            elif attempt == 0:
                time.sleep(2)


def send_heartbeat(pen_id):
    """Send periodic heartbeat to backend. Retries once with a DNS fix
    on failure instead of silently giving up - previously a single DNS
    hiccup (recurring on this device) would make the pen look offline in
    the backend until the NEXT 30s cycle happened to land when DNS was
    briefly working again."""
    for attempt in range(2):
        try:
            import socket as _sock
            s = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            my_ip = s.getsockname()[0]
            s.close()
            requests.post("{0}/pen/heartbeat".format(BACKEND_URL),
                          json={"pen_id": pen_id, "ip": my_ip}, timeout=5)
            return
        except Exception as e:
            if attempt == 0:
                print("[HEARTBEAT] Failed: {0}".format(e))
                _fix_dns()
            # second failure: give up silently, next 30s cycle will retry fresh


# --- Audio Playback -------------------------------------------------------

_current_player = None


def _fix_dns():
    """Restart NetworkManager to recover from the intermittent DNS stub
    resolver breakage (nameserver 127.0.1.1 stops responding) seen on this
    device - recurring root cause of heartbeat/download failures."""
    try:
        subprocess.run(["sudo", "systemctl", "restart", "NetworkManager"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        time.sleep(3)
        print("[AUDIO] Restarted NetworkManager to recover DNS")
    except Exception as e:
        print("[AUDIO] NetworkManager restart failed: {0}".format(e))


def play_audio(audio_url):
    """Download and play MP3 via system audio player. Retries on failure -
    this device's DNS stub resolver intermittently stops responding, which
    previously caused silent download failures (label detected, but no
    chapter audio played)."""
    global _current_player

    if _current_player and _current_player.poll() is None:
        _current_player.terminate()
        _current_player.wait(timeout=1)
        _current_player = None

    tmp_mp3 = "/tmp/axiom_audio.mp3"
    downloaded = False
    last_err = None
    for attempt in range(3):
        try:
            r = requests.get(audio_url, timeout=15, stream=True)
            r.raise_for_status()
            with open(tmp_mp3, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)
            downloaded = True
            break
        except Exception as e:
            last_err = e
            print("[AUDIO] Download attempt {0} failed: {1}".format(attempt + 1, e))
            if attempt == 0:
                # First retry: brief pause, DNS/network may self-recover
                time.sleep(1.5)
            elif attempt == 1:
                # Second retry: force a DNS resolver restart before trying again
                _fix_dns()

    if not downloaded:
        print("[AUDIO] Download failed after 3 attempts: {0}".format(last_err))
        return

    try:
        _current_player = subprocess.Popen(
            [AUDIO_PLAYER, "--mono", "-a", AUDIO_DEVICE, tmp_mp3],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
    except FileNotFoundError:
        print("[AUDIO] Player '{0}' not found".format(AUDIO_PLAYER))
    except Exception as e:
        print("[AUDIO] Playback error: {0}".format(e))


# --- Volume Control ---------------------------------------------------------

_current_volume = 80


def _get_volume():
    try:
        out = subprocess.check_output(["amixer", "get", "Master"]).decode("utf-8", errors="replace")
        for line in out.splitlines():
            if "%" in line:
                pct = line.split("[")[1].split("%")[0]
                return int(pct)
    except Exception:
        pass
    return _current_volume


def set_volume(pct):
    global _current_volume
    pct = max(VOLUME_MIN, min(VOLUME_MAX, pct))
    _current_volume = pct
    try:
        subprocess.run(["amixer", "set", "Master", "{0}%".format(pct)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("[VOL] Volume: {0}%".format(pct))
    except FileNotFoundError:
        print("[VOL] amixer not found")


# --- LED Helpers -------------------------------------------------------------


def led_ok():
    if not HAS_GPIO:
        return
    GPIO.output(LED_GREEN_PIN, GPIO.HIGH)
    time.sleep(1.5)
    GPIO.output(LED_GREEN_PIN, GPIO.LOW)


def led_err():
    """Red LED is repurposed as a capture indicator (see led_capture) -
    kept here only for compatibility; not used in the main loop anymore."""
    if not HAS_GPIO:
        return
    for _ in range(3):
        GPIO.output(LED_RED_PIN, GPIO.HIGH); time.sleep(0.2)
        GPIO.output(LED_RED_PIN, GPIO.LOW);  time.sleep(0.2)


def led_capture():
    """Quick red LED flash on every capture attempt - gives a live visual
    heartbeat that the camera/scan loop is actively running, independent of
    whether a QR code was actually found. Non-blocking (call via Thread)."""
    if not HAS_GPIO:
        return
    GPIO.output(LED_RED_PIN, GPIO.HIGH)
    time.sleep(0.08)
    GPIO.output(LED_RED_PIN, GPIO.LOW)


# --- IP5306 Keep-Alive --------------------------------------------------------

def _ip5306_keepalive():
    """Prevent IP5306 auto-shutoff by keeping CPU slightly active."""
    import hashlib
    while True:
        try:
            time.sleep(20)
            h = hashlib.sha256()
            for _ in range(5000):
                h.update(b"axiom-keepalive")
        except Exception:
            pass


# --- Main Scan Loop -----------------------------------------------------------

_last_label_time = {}
_scan_count = 0


def scan_loop(pen_id):
    """Continuous scan loop with retries and cooldown."""
    set_volume(_get_volume())
    print("[PEN] Fast QR scan mode - interval {0}s, cooldown {1}s".format(SCAN_INTERVAL, SCAN_COOLDOWN))

    while True:
        try:
            # Capture + decode with retries - each retry takes a FRESH frame
            # (not just re-decoding the same stale image), since a blurry/
            # out-of-focus single snapshot will fail identically every time
            # otherwise (this was the actual bug behind "second QR not
            # detected" - same frame decoded 3x instead of recapturing).
            label_id = None
            for attempt in range(QR_RETRY_ATTEMPTS):
                jpeg_path = capture_image()
                threading.Thread(target=led_capture, daemon=True).start()
                label_id = decode_qr(jpeg_path)
                if label_id:
                    break
                if attempt < QR_RETRY_ATTEMPTS - 1:
                    time.sleep(QR_RETRY_DELAY)

            if not label_id:
                print("[PEN] No QR code detected")
                time.sleep(SCAN_INTERVAL)
                continue

            # Cooldown check
            now = time.time()
            last = _last_label_time.get(label_id, 0)
            if now - last < SCAN_COOLDOWN:
                remaining = int(SCAN_COOLDOWN - (now - last))
                print("[PEN] {0} - cooldown ({1}s left)".format(label_id, remaining))
                time.sleep(SCAN_INTERVAL)
                continue

            _last_label_time[label_id] = now

            # Fetch label + audio
            label = fetch_label(label_id)
            text = label.get("text", "")[:60]
            print("[PEN] {0} - {1}".format(label_id, text))

            # Play label detected cue (optional)
            try:
                subprocess.run([AUDIO_PLAYER, "--mono", "-a", AUDIO_DEVICE, "/home/pi/label_detected.mp3"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
            except Exception:
                pass

            play_audio(label["audio_url"])
            threading.Thread(target=led_ok, daemon=True).start()

        except Exception as e:
            err = str(e)
            if "Camera" not in err and "decode" not in err:
                print("[PEN] Error: {0}".format(err))

        time.sleep(SCAN_INTERVAL)


# --- Heartbeat Thread ----------------------------------------------------------


def heartbeat_loop(pen_id):
    while True:
        send_heartbeat(pen_id)
        time.sleep(HEARTBEAT_INTERVAL)


# --- Entry Point -----------------------------------------------------------------

DEBOUNCE_MS = 300
_last_press = 0


def set_boot_volume():
    """Set ALSA mixer to a known-good level on every boot (card 2 = H3 Audio Codec).
    Line Out = analog output stage, DAC = digital gain stage. 97%/95% tuned to be
    loud and clear without clipping on this hardware (speaker wired to L+/L- on
    the PAM8403 OUTPUT side - not L IN, which is the signal input from this board)."""
    try:
        subprocess.run(["amixer", "-c", "2", "set", "Line Out Source", "Stereo"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["amixer", "-c", "2", "set", "Line Out", "97%", "unmute"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["amixer", "-c", "2", "set", "DAC", "95%", "unmute"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("[boot] Volume set: Line Out 97%%, DAC 95%%, Stereo")
    except Exception as e:
        print("[boot] Volume set failed: {0}".format(e))


def play_intro():
    """Play the startup/intro sound once at boot, blocking (so it finishes before
    the scan loop starts grabbing the audio device)."""
    try:
        subprocess.run([AUDIO_PLAYER, "--mono", "-a", AUDIO_DEVICE, "/home/pi/startup.mp3"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        print("[boot] Intro audio played")
    except Exception as e:
        print("[boot] Intro audio failed: {0}".format(e))


def main():
    print("=== AXIOM Smart Pen - Fast QR ===")
    print("Backend: {0}".format(BACKEND_URL))
    print("Camera:  /dev/video{0}".format(CAMERA_INDEX))
    print()

    try:
        with open("/sys/class/net/eth0/address") as f:
            mac = f.read().strip().replace(":", "")[-6:]
    except Exception:
        import uuid
        mac = uuid.uuid4().hex[:6]
    pen_id = "AXIOM-NANOPI-{0}".format(mac.upper())
    print("Pen ID: {0}".format(pen_id))

    threading.Thread(target=_ip5306_keepalive, daemon=True).start()
    print("[boot] IP5306 keep-alive started")

    set_boot_volume()
    play_intro()

    register_ip()

    threading.Thread(target=heartbeat_loop, args=(pen_id,), daemon=True).start()
    print("[boot] Heartbeat thread started")

    if HAS_GPIO:
        print("[boot] LEDs ready (Green=GPIO{0}, Red=GPIO{1})".format(LED_GREEN_PIN, LED_RED_PIN))

    try:
        scan_loop(pen_id)
    except KeyboardInterrupt:
        print("\n[PEN] Shutting down")
    finally:
        if HAS_GPIO:
            GPIO.cleanup()


if __name__ == "__main__":
    main()
