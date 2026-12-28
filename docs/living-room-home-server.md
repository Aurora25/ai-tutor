# Living Room Home Server & Pixel/Android Tablet Setup

Run **Spelling Studio** continuously on a home PC (e.g., your Living Room PC) so kids can open it as a full-screen app on a **Pixel / Android tablet** at the homework table—using the tablet's built-in camera with **zero cloud database** and all progress stored locally in SQLite (`data/ai_tutor.db`).

---

## 0. Copy the Repo to the Living Room Computer

First, copy the `ai_tutor` folder—including Niklas's SQLite progress database (`data/ai_tutor.db`) and your Gemini API key (`.env`)—from this computer to the Living Room PC.

### Option A: Direct Copy Over Home Wi-Fi (`rsync` — Linux / macOS with SSH)

Run this on **this computer** (replace `YOUR_USER@LIVING_ROOM_IP` with the Living Room PC's username and IP address):

```bash
rsync -av --progress \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  --exclude '.git/' \
  /home/sanja/Documents/workspace/ai_tutor/ \
  YOUR_USER@LIVING_ROOM_IP:~/ai_tutor/
```

*(If `rsync` isn't installed, you can use `scp -r /home/sanja/Documents/workspace/ai_tutor YOUR_USER@LIVING_ROOM_IP:~/ai_tutor`.)*

### Option B: USB Flash Drive (Easiest for Windows or No SSH)

1. On **this computer**, bundle the project (including `.env` and `data/ai_tutor.db`) into one archive:
   ```bash
   cd /home/sanja/Documents/workspace
   tar -czf ~/ai_tutor_transfer.tar.gz \
     --exclude='__pycache__' \
     --exclude='*.pyc' \
     --exclude='.git' \
     ai_tutor
   ```
   *(For Windows, a `.zip` is even easier to double-click: `zip -r ~/ai_tutor_transfer.zip ai_tutor -x "*/__pycache__/*" "*.pyc" "*/.git/*"`.)*
2. Copy `~/ai_tutor_transfer.tar.gz` (or `.zip`) onto a USB flash drive.
3. On the **Living Room PC**, copy the archive off the USB drive and extract it (e.g., `tar -xzf ai_tutor_transfer.tar.gz` on Linux/macOS, or right-click → **Extract All…** on Windows).

### Verify Python Dependencies on the Living Room PC

Inside the copied `ai_tutor` folder on the Living Room PC, make sure `requests` and `segno` (or `requirements.txt`) are installed:

```bash
cd ~/ai_tutor
python3 -m pip install -r requirements.txt
```

> **Important Reminder for Future Code Updates:**  
> Once Niklas starts practicing on the Living Room PC, **that machine's `data/ai_tutor.db` is the source of truth** for his mastery levels, attempts, and treasure tokens. When pushing future code updates from this computer, **always exclude `data/` and `.env`** so you never overwrite his progress:
> ```bash
> rsync -av --progress \
>   --exclude 'data/' \
>   --exclude '.env' \
>   --exclude '__pycache__/' \
>   --exclude '*.pyc' \
>   --exclude '.git/' \
>   /home/sanja/Documents/workspace/ai_tutor/ \
>   YOUR_USER@LIVING_ROOM_IP:~/ai_tutor/
> ```

---

## 1. Auto-Start the Server on the Living Room PC

### Option A: Fedora / Linux (`systemd --user` — Recommended)

Create a user service so Spelling Studio starts automatically on boot and restarts cleanly if interrupted:

```bash
mkdir -p ~/.config/systemd/user
cat <<'EOF' > ~/.config/systemd/user/ai-tutor.service
[Unit]
Description=First Grade AI Tutor — Spelling Studio
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/home/YOUR_USER/Documents/workspace/ai_tutor
ExecStart=/usr/bin/python3 -m src.server --host 0.0.0.0 --port 8000
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
```

*(Replace `/home/YOUR_USER/Documents/workspace/ai_tutor` with your actual repo path. Add `--mode local_ollama` or `--mode gemini` if you want to pin the default vision mode.)*

Enable and start the service, and enable lingering so it keeps running even when nobody is logged into the desktop session:

```bash
systemctl --user daemon-reload
systemctl --user enable --now ai-tutor.service
sudo loginctl enable-linger "$USER"
```

Check status or logs anytime:

```bash
systemctl --user status ai-tutor.service
journalctl --user -u ai-tutor.service -f
```

### Option B: Windows / macOS

- **macOS**: Run `python3 -m src.server --host 0.0.0.0 --port 8000` in Terminal, or wrap it in a `~/Library/LaunchAgents/com.local.ai-tutor.plist` agent. Allow incoming connections when macOS prompts for Python.
- **Windows**: Run `python -m src.server --host 0.0.0.0 --port 8000` in PowerShell (or add a Task Scheduler task "At startup"), and allow Python through **Windows Defender Firewall** on **Private networks**.

---

## 2. Open Port `8000/tcp` in Fedora Firewall

On Fedora, `firewalld` blocks incoming LAN traffic on port 8000 by default. Open it permanently:

```bash
sudo firewall-cmd --permanent --add-port=8000/tcp
sudo firewall-cmd --reload
```

Verify the port is open:

```bash
sudo firewall-cmd --list-ports
```

---

## 3. Keep the Home Address Stable

Find your Living Room PC's local IP or hostname:

```bash
hostname -I
hostname
```

To prevent the tablet bookmark from breaking when your router renews DHCP leases, pick one:

1. **Router DHCP Reservation (Most Reliable)**: In your home router admin page (e.g., `192.168.1.1`), assign a static/reserved LAN IP to the Living Room PC's MAC address (e.g., `192.168.1.50`).
2. **mDNS `.local` Hostname**: On Fedora/macOS (with `avahi-daemon` running), you can also reach the PC at `http://<hostname>.local:8000/spelling` on most modern Android/Pixel devices.

---

## 4. Install Spelling Studio on the Pixel / Android Tablet

Make sure the tablet is on the **same home Wi-Fi network**, then:

1. Open **Chrome** on the Pixel / Android tablet.
2. Navigate to:
   ```text
   http://<living-room-ip>:8000/spelling
   ```
   *(Example: `http://192.168.1.50:8000/spelling`)*
3. Tap the **⋮** menu in the top-right corner of Chrome.
4. Tap **Add to Home screen** (or **Install app**) → **Install**.
5. Launch **Spelling** from the tablet Home screen—it opens **full-screen** without browser address bars!

### Taking Handwriting Photos Right on the Tablet

- Whenever a word is in **Paper Photo** mode (Practice, Teach Step 2 Copy, or Teach Step 3 Spell), tap the big **`📷 Take Photo`** button right on the tablet screen.
- Android opens the rear camera directly; snap a clear photo of the handwritten word on paper, and Spelling Studio grades spelling + Grade 1 letter reversals right on the tablet!
- The QR code is tucked neatly under *"Or scan QR with another phone"* on touch screens so kids get a distraction-free 1-tap camera flow.
- **Note on `🎤 Spell Out Loud`**: Browser microphone recording requires a secure context—it works automatically on `localhost` or over HTTPS (such as **Tailscale HTTPS**); on plain `http://<lan-ip>`, kids can use **📷 Paper Photo** or **⌨️ Type It**.

---

## 5. Trusted Local HTTPS with Tailscale (`tailscale serve`) — Unlocks `🎤` Mic & `2x` Auto-Zoom Camera

Chrome on Pixel/Android requires **HTTPS** to unlock both **`🎤 Spell Out Loud`** and the **`2x` auto-zoom in-app camera viewfinder** (on plain HTTP it falls back to the native camera picker). With **Tailscale Serve**, you get a real trusted HTTPS certificate right on your own Living Room PC—**100% local hosting, zero cloud database, and zero open router ports**:

1. **Install Tailscale** (free personal plan) on both the Living Room PC and your Pixel/Android tablet, signed into the same account, and enable **HTTPS Certificates** in the Tailscale Admin Console (*DNS → Enable HTTPS*).
2. **Expose local port `8000` over trusted HTTPS** on the Living Room PC:
   ```bash
   sudo tailscale serve --bg 8000
   ```
   Tailscale prints your private HTTPS URL, e.g. `https://<your-pc>.tailXXXX.ts.net`. *(To stop later: `sudo tailscale serve off`.)*
3. **Point QR codes straight to HTTPS** by adding one line to `.env` in your `ai_tutor` folder and restarting the server:
   ```env
   PUBLIC_BASE_URL=https://<your-pc>.tailXXXX.ts.net
   ```
   Now open `https://<your-pc>.tailXXXX.ts.net/spelling` on the Pixel/Android tablet and tap **Add to Home screen**—both **`🎤 Spell Out Loud`** and **`2x` auto-zoom camera** work seamlessly at home *and* away from home, all talking directly to your local SQLite DB over encrypted WireGuard!
