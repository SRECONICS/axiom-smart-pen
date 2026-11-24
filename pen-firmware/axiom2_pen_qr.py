#!/usr/bin/env python3
"""AXIOM Smart Pen (device 2) - QR-based scan -> fetch -> play loop.

Python 3.5 compatible (no f-strings). Captures from the USB camera, decodes
any QR code visible (local zbarimg, full angle sweep via ImageMagick convert),
and on a valid label match fetches the matching pre-generated TTS audio from
the real backend and plays it.

Hardening added from device-1 lessons learned:
- Camera device node can change across reboots/reconnects (/dev/video0 vs
  /dev/video1) -> auto-detect instead of hardcoding.
- Transient DNS/network blips happen -> retry the backend fetch a few times
  with a short backoff before giving up on one scan.
- The process must not die silently -> every loop iteration is wrapped,
  and this script is deployed as a systemd service with Restart=always so a
  crash (camera, network, anything) self-heals without manual intervention.
- Speaker volume kept moderate (set separately via amixer) to avoid the
  clipping/crackle distortion found on device 1 at high gain.
"""
import subprocess, time, re, os, sys, json, glob, threading, socket as _socket
import urllib.request

BACKEND = "https://www.devnodetechnologies.site"
CAP_PATH = "/tmp/pen_cap.jpg"
ROT_PATH = "/tmp/pen_rot.jpg"
AUDIO_PATH = "/tmp/pen_audio.mp3"
LABEL_RE = re.compile(r"^\d+[A-Z]\d+-\d+$")  # e.g. 1A1-1

PEN_ID = "AXIOM-NANOPI-02"
HEARTBEAT_INTERVAL = 20  # seconds
INTRO_AUDIO_PATH = "/home/pi/axiom_intro.mp3"

ANGLES = [0] + list(range(15, 360, 15))

last_label = None
last_play_time = 0
COOLDOWN_SEC = 1.5
FETCH_RETRIES = 3
FETCH_RETRY_DELAY = 1.5
LOOP_DELAY = 0.2

_camera_device = None


def log(msg):
    ts = time.strftime("%H:%M:%S")
    print("[{0}] {1}".format(ts, msg))
    sys.stdout.flush()


def detect_camera():
    """Find a working /dev/videoN node; cache it but re-check if capture fails."""
    global _camera_device
    candidates = sorted(glob.glob("/dev/video*"))
    if "/dev/video1" in candidates:
        _camera_device = "/dev/video1"
    elif candidates:
        _camera_device = candidates[0]
    else:
        _camera_device = None
    return _camera_device


def capture():
    """-S 3 skips 3 warm-up frames so the sensor's auto-exposure/focus has
    settled before the kept frame is grabbed - without this, a freshly
    presented page is often blurry (found on device 1: the QR decode retry
    loop was redecoding the SAME blurry frame 3x instead of recapturing,
    which meant it could never succeed no matter how many retries ran)."""
    global _camera_device
    if _camera_device is None or not os.path.exists(_camera_device):
        detect_camera()
    if _camera_device is None:
        log("no camera device found (/dev/video*) - is the USB camera connected?")
        return False
    if os.path.exists(CAP_PATH):
        os.remove(CAP_PATH)
    subprocess.call(
        ["fswebcam", "-d", _camera_device, "-r", "1280x720", "-S", "3", "--no-banner", CAP_PATH],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if os.path.exists(CAP_PATH):
        return True
    log("capture failed on {0}, re-detecting camera...".format(_camera_device))
    old = _camera_device
    detect_camera()
    if _camera_device and _camera_device != old:
        subprocess.call(
            ["fswebcam", "-d", _camera_device, "-r", "1280x720", "-S", "3", "--no-banner", CAP_PATH],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    return os.path.exists(CAP_PATH)


def try_decode():
    for angle in ANGLES:
        src = CAP_PATH
        if angle:
            subprocess.call(
                ["convert", CAP_PATH, "-rotate", str(angle), "-background", "black", ROT_PATH],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            src = ROT_PATH
        p = subprocess.Popen(
            ["zbarimg", "--quiet", "-Sdisable", "-Sqrcode.enable", src],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        out, _ = p.communicate()
        out = out.decode("utf-8", "replace")
        for line in out.splitlines():
            if line.startswith("QR-Code:"):
                data = line[len("QR-Code:"):].strip()
                if LABEL_RE.match(data):
                    return data, angle
    return None, None


USER_AGENT = (
    "Mozilla/5.0 (X11; Linux armv7l) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def _get(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def fetch_label(label):
    """GET /labels/<label> with retries - survives transient DNS/network blips
    (seen repeatedly on device 1, e.g. after a WiFi radio hiccup). Sends a
    browser-like User-Agent since Cloudflare's bot protection returns 403
    for Python's default urllib User-Agent."""
    last_err = None
    for attempt in range(1, FETCH_RETRIES + 1):
        try:
            resp = _get(BACKEND + "/labels/" + label, timeout=10)
            return json.loads(resp.read().decode())
        except Exception as e:
            last_err = e
            log("fetch attempt {0}/{1} failed: {2}".format(attempt, FETCH_RETRIES, e))
            if attempt < FETCH_RETRIES:
                time.sleep(FETCH_RETRY_DELAY)
    raise last_err


def fetch_and_play(label):
    global last_label, last_play_time
    now = time.time()
    if label == last_label and (now - last_play_time) < COOLDOWN_SEC:
        return
    log("DETECTED: {0} - fetching audio...".format(label))
    try:
        data = fetch_label(label)
        info = data.get("label", data)
        audio_url = info.get("audio_url")
        text = info.get("text", "")
        if not audio_url:
            log("ERROR: no audio_url in response for {0}: {1}".format(label, data))
            return
        audio_bytes = None
        last_audio_err = None
        for attempt in range(1, FETCH_RETRIES + 1):
            try:
                audio_resp = _get(audio_url, timeout=20)
                audio_bytes = audio_resp.read()
                break
            except Exception as e:
                last_audio_err = e
                log("audio download attempt {0}/{1} failed: {2}".format(attempt, FETCH_RETRIES, e))
                if attempt < FETCH_RETRIES:
                    time.sleep(FETCH_RETRY_DELAY)
        if audio_bytes is None:
            raise last_audio_err
        with open(AUDIO_PATH, "wb") as f:
            f.write(audio_bytes)
        log("PLAYING: {0} - \"{1}\"".format(label, text[:60]))
        subprocess.call(["mpg123", "-q", AUDIO_PATH])
        log("DONE: {0}".format(label))
        last_label = label
        last_play_time = time.time()
    except Exception as e:
        log("ERROR fetching/playing {0}: {1}".format(label, e))


def _get_local_ip():
    """Best-effort local IP detection for the heartbeat payload."""
    try:
        s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


def heartbeat_loop():
    """Tells the backend this pen is alive every HEARTBEAT_INTERVAL seconds,
    so the app's pen status screen shows real online/offline state instead
    of always being blank (the backend previously only ever tracked one
    hardcoded device-1 pen and never heard from device 2 at all).

    Re-fetches the local IP every cycle instead of caching it once at thread
    start - otherwise a DHCP IP change mid-session (seen on device 1) would
    get reported to the backend forever with a stale, wrong IP."""
    while True:
        try:
            ip = _get_local_ip()
            req = urllib.request.Request(
                BACKEND + "/pen/heartbeat",
                data=json.dumps({"pen_id": PEN_ID, "ip": ip}).encode(),
                headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            )
            urllib.request.urlopen(req, timeout=10)
        except Exception as e:
            log("heartbeat failed: {0}".format(e))
        time.sleep(HEARTBEAT_INTERVAL)


def set_boot_volume():
    """Set ALSA mixer to a known-good level on every boot (card 2 = H3 Audio
    Codec). 97%/95% Stereo tuned on device 1's identical hardware to be loud
    and clear without clipping."""
    try:
        subprocess.call(["amixer", "-c", "2", "set", "Line Out Source", "Stereo"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.call(["amixer", "-c", "2", "set", "Line Out", "97%", "unmute"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.call(["amixer", "-c", "2", "set", "DAC", "95%", "unmute"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        log("Volume set: Line Out 97%, DAC 95%, Stereo")
    except Exception as e:
        log("Volume set failed: {0}".format(e))


def main():
    log("=== AXIOM Smart Pen (device 2) - QR scan loop starting ===")
    log("Backend: " + BACKEND)
    set_boot_volume()
    threading.Thread(target=heartbeat_loop, daemon=True).start()
    if os.path.exists(INTRO_AUDIO_PATH):
        log("playing startup intro audio")
        subprocess.Popen(
            ["mpg123", "-q", INTRO_AUDIO_PATH],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    else:
        log("WARNING: intro audio not found at {0}".format(INTRO_AUDIO_PATH))
    detect_camera()
    log("Camera device: " + str(_camera_device))
    while True:
        try:
            if not capture():
                log("capture failed, retrying...")
                time.sleep(LOOP_DELAY)
                continue
            label, angle = try_decode()
            if label:
                fetch_and_play(label)
        except Exception as e:
            log("loop error: {0}".format(e))
        time.sleep(LOOP_DELAY)


if __name__ == "__main__":
    main()
