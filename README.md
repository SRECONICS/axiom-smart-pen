<div align="center">

<img src="https://capsule-render.vercel.app/api?type=waving&color=0:2b6cb0,100:1a365d&height=220&section=header&text=AXIOM%20Smart%20Pen&fontSize=52&fontColor=ffffff&animation=fadeIn&fontAlignY=38&desc=Point.%20Scan.%20Listen.&descAlignY=58&descSize=20" width="100%"/>

<a href="https://github.com/SRECONICS/axiom-smart-pen">
<img src="https://readme-typing-svg.demolab.com/?font=Fira+Code&weight=600&size=24&duration=2800&pause=900&color=2B6CB0&center=true&vCenter=true&multiline=true&repeat=true&width=700&height=70&lines=A+QR-code+pen+that+reads+books+out+loud;No+app+pairing.+No+bluetooth.+Just+point+and+listen.;Built+on+a+%2415+single-board+computer." alt="Typing SVG" />
</a>

<br/>

![Platform](https://img.shields.io/badge/platform-NanoPi%20Duo2-2b6cb0?style=for-the-badge&logo=linux&logoColor=white)
![Python](https://img.shields.io/badge/python-3.5%2F3.x-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Backend](https://img.shields.io/badge/backend-Flask%20%7C%20Render-000000?style=for-the-badge&logo=flask&logoColor=white)
![Storage](https://img.shields.io/badge/storage-Cloudflare%20R2-F38020?style=for-the-badge&logo=cloudflare&logoColor=white)
![Status](https://img.shields.io/badge/status-field%20tested-success?style=for-the-badge)

<br/>

<img src="https://raw.githubusercontent.com/Tarikul-Islam-Anik/Animated-Fluent-Emojis/master/Emojis/Objects/Open%20Book.png" width="90"/>

</div>

---

### ✨ What is AXIOM?

AXIOM is a low-cost, embedded **"talking pen."** Each paragraph of a storybook is tagged with a small QR label; when the pen's camera sees one, it decodes the label, fetches that paragraph's pre-generated audio from the cloud, and plays it **instantly** through a built-in speaker.

> Originally an OCR pen (reading raw text live). Migrated to a **QR-code architecture** — trading "read anything" for "read anything we've labeled," in exchange for near-instant, rock-solid recognition.

```mermaid
sequenceDiagram
    participant Page as 📖 Printed Page + QR
    participant Pen as 🖊️ NanoPi Duo2 (the pen)
    participant API as ☁️ Flask backend (Render)
    participant R2 as 🗄️ Cloudflare R2

    Pen->>Page: 1. Capture frame (USB camera)
    Pen->>Pen: 2. Decode QR (pyzbar / zbarimg)
    Pen->>API: 3. GET /labels/<id>
    API-->>Pen: text + presigned audio URL
    Pen->>R2: 4. Download MP3
    Pen->>Pen: 5. Play via amp + speaker 🔊
    Pen-->>API: heartbeat + IP (every ~20-30s)
```

Everything after step 1 happens in **under a couple of seconds** — no cloud OCR round-trip, just a direct ID lookup.

---

### 📱 App screenshots

<div align="center">
<table>
<tr>
<td align="center"><b>Home</b></td>
<td align="center"><b>Analytics — Students</b></td>
</tr>
<tr>
<td><img src="assets/screenshots/home-dashboard.png" width="260"/></td>
<td><img src="assets/screenshots/analytics-students.png" width="260"/></td>
</tr>
<tr>
<td align="center"><b>Analytics — AI Insights</b></td>
<td align="center"><b>Ask AXIOM (AI assistant)</b></td>
</tr>
<tr>
<td><img src="assets/screenshots/analytics-ai-insights.png" width="260"/></td>
<td><img src="assets/screenshots/ask-axiom-assistant.png" width="260"/></td>
</tr>
</table>
</div>

The companion Android app lets a teacher/parent upload books, auto-generate per-paragraph audio, track each student's reading progress, and ask a built-in AI assistant questions about the class — *"Which students need extra help?"*

---

### 📷 Product photos

<div align="center">

_Coming soon — photos of the sealed pen, the PAM8403/speaker wiring, and the NanoPi board._

</div>

---

### 🔧 Hardware

| Component | Role |
|---|---|
| 🧠 **NanoPi Duo2** (armv7l, Python 3.5.2) | Main compute — runs the whole scan→play loop |
| 📷 **USB camera** ("openaicam") | Reads the QR label — `/dev/video1`, not the unused onboard CSI port `/dev/video0` |
| 🔊 **H3 Audio Codec + PAM8403 amp** | Drives the speaker — wired to the amp's `L+`/`L-` output pins, not the signal-input side |
| 📶 **Onboard WiFi** (brcmfmac) | Backend connectivity — known to be flaky, handled by the watchdog (see below) |
| 🏷️ **Printed QR labels** | One per paragraph, generated alongside each book's content |

Two physical pens exist — **AXIOM 1** and **AXIOM 2** — running near-identical, independently hardened firmware.

---

### 📂 Repo structure

```
axiom-smart-pen/
├── pen-firmware/
│   ├── axiom1_pen_fastqr.py   # AXIOM 1 — PIL + pyzbar decode loop
│   └── axiom2_pen_qr.py       # AXIOM 2 — zbarimg + ImageMagick rotation sweep
├── systemd/
│   ├── axiom1-pen-qr.service
│   ├── axiom1-wifi-watchdog.service / .sh
│   ├── axiom2-pen-qr.service
│   └── axiom2-wifi-watchdog.service / .sh
├── assets/
│   ├── screenshots/
│   └── product-photos/
└── docs/
```

> The Flask backend (Render + Cloudflare R2) lives in a separate private repo — this repo is **pen-side firmware only**.

---

### 🧩 Two pens, two decode strategies

| | AXIOM 1 | AXIOM 2 |
|---|---|---|
| QR decode | `pyzbar` via PIL-decoded frames | `zbarimg` CLI, full 360° rotation sweep |
| Why | Avoids OpenCV dependency hell on this ancient OS | Already hardened with camera auto-detect + retries |
| Logging | Logs every "no QR" cycle | Logs only on detection/error (quieter) |

Both converge on the same backend contract (`/labels/<id>`, `/pen/heartbeat`) and the same self-healing, systemd-managed deployment model.

---

### 🚀 Deployment (per pen)

```bash
# 1. Copy the firmware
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

**That's it.** The pen boots, connects to WiFi, sets its speaker volume, plays an intro chime, registers with the backend, and starts scanning — zero manual steps. A full `sudo reboot` test brings everything back within ~10 seconds.

<details>
<summary><b>📦 Dependencies (one-time, per pen)</b></summary>

```bash
# AXIOM 1 (PIL + pyzbar — avoids OpenCV entirely)
sudo apt install python3-pil fswebcam mpg123
pip3 install requests pyzbar          # via piwheels; see Known Issues if this struggles

# AXIOM 2 (zbarimg — no Python image libs needed at all)
sudo apt install zbar-tools imagemagick fswebcam mpg123
```

</details>

---

### 🩹 Known issues — and how we handled them

<details open>
<summary><b>Click to expand the full battle log 🪲</b></summary>

This hardware/OS combo (an old armv7l image running Python 3.5.2) fought us on nearly every front. Each fix below is baked into the firmware/systemd configs in this repo.

| Symptom | Root cause | Fix |
|---|---|---|
| QR never detected, ever | `CAMERA_INDEX` pointed at `/dev/video0` (unused CSI port) instead of `/dev/video1` | Hardcoded/auto-detect the correct device |
| QR detected once, nothing on the next label | Decode retries re-decoded the *same stale frame* | Recapture a fresh frame on every retry |
| QR frame always blurry | Camera needs a few frames to settle focus after a page swap | `fswebcam -S 3` (skip 3 warm-up frames) |
| `pip3 install numpy/opencv` fails or hangs | pip 8.1.1 has broken SSL/retry handling, defaults to a Python-3.5-incompatible build | Direct wheel download from piwheels via raw `urllib`, bypassing pip |
| `import cv2` fails after installing it | piwheels OpenCV build needs newer `libjpeg`/`libwebp`/`libpng` than this OS ships | **Avoided OpenCV entirely** — PIL+pyzbar (AXIOM 1) or `zbarimg` CLI (AXIOM 2) |
| Pen randomly goes "offline", comes back later | `brcmfmac` WiFi chip intermittently crashes (`-110 ETIMEDOUT`) | Watchdog checks real DNS resolution every 30s → restarts NetworkManager → full driver reload if needed |
| Heartbeat fails even though WiFi link is up | DNS *resolution* breaks even when the link/gateway is reachable | Retry + explicit NetworkManager restart in heartbeat/label-fetch/audio-download paths |
| Backend shows stale/wrong IP after DHCP renewal | IP fetched once at startup, cached forever | Re-fetch local IP every heartbeat cycle |
| Intro chime delayed or skipped | `Wants=network-online.target` blocked the whole script on a flaky WiFi handshake | Removed the network dependency — script starts immediately at boot |
| Speaker crackles / wrong volume | Speaker wired to amp's **input** (`L IN`) instead of **output** (`L+`/`L-`) | Rewired correctly; volume locked at 97%/95% on every boot via `alsactl store` |
| Logs show nothing despite script running | Python stdout fully buffered under systemd (non-TTY) | `PYTHONUNBUFFERED=1` + `python3 -u` in every service unit |

</details>

---

### 🛡️ Resilience model

Every pen needs **zero physical/manual intervention** after initial setup:

- 🔁 **`Restart=always`** on the scan loop — any crash self-heals within seconds
- 📡 **WiFi watchdog** — independently monitors and recovers from chip instability
- 🔄 **Retry + self-healing network calls** — heartbeat, label fetch, and audio download all survive transient DNS/connection blips
- ⚙️ **Boot-time self-configuration** — volume, intro audio, and IP registration happen automatically, in order

---

<div align="center">

### 💬 Built by

**DevNode Technologies**

<img src="https://capsule-render.vercel.app/api?type=waving&color=0:1a365d,100:2b6cb0&height=100&section=footer" width="100%"/>

</div>
