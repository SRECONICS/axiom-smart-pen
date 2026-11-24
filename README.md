# 📖✨ AXIOM Smart Pen

> A QR-code reading pen that turns any printed page into audio — point it at a paragraph, and it reads aloud in real time.

AXIOM is a low-cost, embedded "talking pen" built on the NanoPi Duo2. Each paragraph of a storybook is tagged with a small QR label; when the pen's camera sees one, it decodes the label, fetches that paragraph's pre-generated audio from the cloud, and plays it instantly through a built-in speaker. No app pairing, no bluetooth — just point and listen.

Originally built as an OCR-based pen (reading raw text via EasyOCR), the project was migrated to a **QR-code architecture** for dramatically better speed and reliability — trading "read anything" for "read anything we've labeled," in exchange for near-instant, rock-solid recognition.

---

## 🧠 How it works

```
   ┌──────────────┐        ┌──────────────┐        ┌───────────────────┐
   │  Printed page │  USB   │   NanoPi Duo2 │  HTTPS │   Flask backend    │
   │  + QR labels  │ camera │  (the "pen")  │◄──────►│  (Render + R2)     │
   └──────────────┘◄───────┤               │        └───────────────────┘
                            │ 1. capture    │                │
                            │ 2. decode QR  │                │ /labels/<id>
                            │ 3. fetch label│───────────────►│ → {text, audio_url}
                            │ 4. download   │                │
                            │    audio (R2) │        ┌───────▼────────┐
                            │ 5. play (amp+ │        │ Cloudflare R2  │
                            │    speaker)   │        │ (MP3 storage)  │
                            └───────────────┘        └────────────────┘
```

1. **Capture** — the pen's USB camera grabs a frame of whatever page is in front of it.
2. **Decode** — the frame is scanned for a QR code (`pyzbar`/`zbarimg`), which encodes a label ID like `1A4-3` (book 1, chapter A4, paragraph 3).
3. **Fetch** — the pen calls the backend's `/labels/<id>` endpoint, which returns the paragraph text and a presigned audio URL.
4. **Download & play** — the MP3 (pre-generated via TTS, stored in Cloudflare R2) is downloaded and played through the onboard speaker.
5. **Heartbeat** — in the background, the pen reports its online status and current IP to the backend every ~20–30s, so it shows up live in the app's pen-status screen.

Everything after step 1 happens in under a couple of seconds — there's no cloud OCR round-trip, just a direct ID lookup.

---

## 📱 App screenshots

| Home | Analytics — Students |
|---|---|
| ![Home dashboard](assets/screenshots/home-dashboard.png) | ![Analytics students](assets/screenshots/analytics-students.png) |

| Analytics — AI Insights | Ask AXIOM (AI assistant) |
|---|---|
| ![AI insights](assets/screenshots/analytics-ai-insights.png) | ![Ask AXIOM](assets/screenshots/ask-axiom-assistant.png) |

The companion Android app lets a teacher/parent upload books, auto-generate per-paragraph audio, track each student's reading progress, and ask a built-in AI assistant questions about the class ("Which students need extra help?").

---

## 📷 Product photos

_Coming soon — physical photos of the sealed pen, PAM8403/speaker wiring, and the NanoPi board will be added here._

---

## 🔧 Hardware

| Component | Role |
|---|---|
| **NanoPi Duo2** (armv7l, Python 3.5.2) | Main compute — runs the whole scan→play loop |
| **USB camera** ("openaicam") | Reads the QR label — note: `/dev/video1`, NOT the unused onboard CSI port `/dev/video0` |
| **H3 Audio Codec + PAM8403 amp** | Drives the onboard speaker — output wired to the amp's `L+`/`L-` pins, not the signal-input side |
| **Onboard WiFi** (brcmfmac chipset) | Connects to the same hotspot/network for backend access — known to be flaky (see [Known Issues](#-known-issues--how-we-handled-them)) |
| **Printed QR labels** | One per paragraph, generated alongside each book's content |

Two physical pens exist in this project — **AXIOM 1** and **AXIOM 2** — running near-identical firmware with minor implementation differences (see below).

---

## 📂 Repo structure

```
axiom-smart-pen/
├── pen-firmware/
│   ├── axiom1_pen_fastqr.py   # AXIOM 1 — PIL + pyzbar based decode loop
│   └── axiom2_pen_qr.py       # AXIOM 2 — zbarimg + ImageMagick angle-sweep decode loop
├── systemd/
│   ├── axiom1-pen-qr.service
│   ├── axiom1-wifi-watchdog.service
│   ├── axiom1-wifi-watchdog.sh
│   ├── axiom2-pen-qr.service
│   ├── axiom2-wifi-watchdog.service
│   └── axiom2-wifi-watchdog.sh
└── docs/
    └── (deployment notes, troubleshooting)
```

The Flask backend (Render + Cloudflare R2) lives in a separate private repo and is **not** included here — this repo is the pen-side firmware only.

---

## 🧩 Why two slightly different firmware implementations?

| | AXIOM 1 | AXIOM 2 |
|---|---|---|
| QR decode | `pyzbar` (Python) via PIL-decoded frames | `zbarimg` (CLI) with a full 360° rotation sweep via ImageMagick |
| Why | Avoids a dependency hell with OpenCV on this ancient OS image (see below) | Was already hardened with camera auto-detect + retry logic from earlier lessons |
| Scan log verbosity | Logs every "no QR detected" cycle | Only logs on detection/error (quieter) |

Both converge on the same backend contract (`/labels/<id>`, `/pen/heartbeat`) and the same systemd-managed, self-healing deployment model.

---

## 🚀 Deployment (per pen)

```bash
# 1. Copy the firmware + place on the device
scp pen-firmware/axiom1_pen_fastqr.py pi@<pen-ip>:/home/pi/

# 2. Install the systemd units
scp systemd/axiom1-pen-qr.service systemd/axiom1-wifi-watchdog.service pi@<pen-ip>:/tmp/
ssh pi@<pen-ip> '
  sudo cp /tmp/axiom1-pen-qr.service /etc/systemd/system/
  sudo cp /tmp/axiom1-wifi-watchdog.service /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable --now axiom1-pen-qr.service
  sudo systemctl enable --now axiom1-wifi-watchdog.service
'
```

**That's it** — the pen now boots, connects to WiFi, sets its speaker volume, plays an intro chime, registers itself with the backend, and starts scanning, all without any manual steps. A full `sudo reboot` test should bring everything back up automatically within ~10 seconds.

### Dependencies (per pen, one-time)

```bash
# AXIOM 1 (PIL + pyzbar path — avoids OpenCV entirely)
sudo apt install python3-pil fswebcam mpg123
pip3 install requests pyzbar          # via piwheels; see Known Issues if this struggles

# AXIOM 2 (zbarimg path — no Python image libs needed at all)
sudo apt install zbar-tools imagemagick fswebcam mpg123
```

---

## 🩹 Known issues — and how we handled them

This hardware/OS combination (an old armv7l image running Python 3.5.2) fought us on nearly every front. Each fix below is baked into the firmware/systemd configs in this repo:

| Symptom | Root cause | Fix |
|---|---|---|
| QR never detected, ever | `CAMERA_INDEX` pointed at `/dev/video0` (unused CSI port) instead of `/dev/video1` (the real USB camera) | Hardcoded/auto-detect the correct device |
| QR detected once, then nothing on the next label | Decode retries re-decoded the *same stale frame* instead of recapturing — a blurry snapshot fails identically every time | Recapture a fresh frame on every retry |
| QR frame always blurry | Camera needs a few frames to settle focus/exposure after a page swap | `fswebcam -S 3` (3 warm-up frames skipped before the kept frame) |
| `pip3 install numpy/opencv` fails or hangs | pip 8.1.1 on this ancient OS has broken retry/SSL handling, and defaults to a modern numpy/opencv build incompatible with Python 3.5 | Direct wheel download from piwheels via raw `urllib`, bypassing pip entirely; pinned known-compatible versions |
| `import cv2` fails after installing it | The piwheels OpenCV build needs a newer `libjpeg`/`libwebp`/`libpng`/gstreamer/ffmpeg stack than this OS ships | **Avoided OpenCV entirely** — AXIOM 1 uses PIL (`python3-pil`, apt-installable, zero dependency chain) + `pyzbar`; AXIOM 2 uses the `zbarimg` CLI tool directly |
| Pen randomly goes "offline" in the backend, comes back later | The onboard `brcmfmac` WiFi chip intermittently crashes the radio link (`-110 ETIMEDOUT`, `chanspec failed`) | `*-wifi-watchdog.service`: checks real DNS resolution every 30s, restarts NetworkManager on failure, and does a full driver reload (`rmmod`/`modprobe brcmfmac`) if that alone doesn't recover it |
| Heartbeat keeps failing even though the WiFi link is up | DNS *resolution* specifically breaks (stub resolver stops responding) even when the link/gateway is reachable | Retry + explicit `NetworkManager` restart baked into the heartbeat/label-fetch/audio-download paths, not just the watchdog |
| Backend reports a stale/wrong IP after a DHCP renewal | IP was fetched once at startup and cached forever in the heartbeat thread | Re-fetch the local IP on every heartbeat cycle |
| Intro chime / boot sequence delayed or skipped | `systemd` unit had `Wants=network-online.target`, so the whole script (including the local, no-network-needed intro audio) waited on a flaky WiFi handshake before even starting | Removed the network dependency — the script starts immediately at boot; network-dependent steps (heartbeat, registration) retry independently |
| Speaker crackles / plays at the wrong volume | Speaker wire was connected to the amp's **input** (`L IN`) instead of **output** (`L+`/`L-`) pins — easy to mix up on the PAM8403's two-sided pinout | Rewired to the correct output pins; volume locked to a tested 97%/95% (Line Out/DAC) level on every boot, persisted via `alsactl store` |
| Logs show nothing even though the script is clearly running | Python's stdout is fully buffered when not attached to a TTY (i.e. under systemd) | `Environment=PYTHONUNBUFFERED=1` + `python3 -u` in every service unit |

---

## 🛡️ Resilience model

Every pen is designed to need **zero physical/manual intervention** after initial setup:

- **`Restart=always`** on the scan-loop service — any crash (camera, decode, network) self-heals within seconds.
- **WiFi watchdog** — independently monitors and recovers from the chip's known instability.
- **Retry + self-healing network calls** — heartbeat, label fetch, and audio download all retry through transient DNS/connection blips before giving up on a single attempt.
- **Boot-time self-configuration** — volume, intro audio, and IP registration all happen automatically, in the right order, without waiting on anything fragile.

---

## 📜 License

Internal/educational project — see repository owner for usage terms.
