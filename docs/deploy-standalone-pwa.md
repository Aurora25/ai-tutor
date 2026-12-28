# Deploying Spelling Studio as a Standalone Offline-First PWA

This guide explains how to host **Spelling Studio** as a 100% static, installable HTTPS web app (**GitHub Pages** or **Cloudflare Pages**) so any family or friend can install it on a Pixel/Android phone or tablet—with **zero server needed**, **IndexedDB local progress**, **BYOK free Gemini API key** for `📷` Camera & `🎤` Mic, and optional **Home PC Backup Sync**.

---

## 1. Build the Static PWA Bundle

From the repository root, run the single-command builder:

```bash
python3 scripts/build_standalone_pwa.py
```

This generates a self-contained static site in **`dist/pwa/`** containing:
- `index.html` (standalone Spelling Studio with relative `./static/` paths and Service Worker registration)
- `manifest.json` & `sw.js` (offline-first caching + network-first `curriculum.json` auto-updates)
- `curriculum.json` (Grade 1 word bank, unit guides, tiers, theme, and handwriting reversal drills)
- `static/` (`spelling.css`, `spelling.js`, `styles.css`, SVG icons, and `standalone/*.js`)

---

## 2. Push This Repo to GitHub

If you haven't already pushed to GitHub:

```bash
git remote add origin https://github.com/<YOUR_USERNAME>/<YOUR_REPO>.git
git push -u origin feat/standalone-pwa
```

*(Once ready, merge `feat/standalone-pwa` into `main` so your default branch deploys automatically.)*

---

## 3. Deploy `dist/pwa/` (Choose One Free Static Host)

Both options give you **automatic free HTTPS** (unlocking Chrome's `2x` auto-zoom camera viewfinder and `🎤 Spell Out Loud` microphone on Pixel/Android!).

### Option A: Cloudflare Pages (Recommended — Fastest & Easiest)

- **Why choose it:** Zero-config builds on every `git push`, instant global CDN, and clean root URL (`https://spelling-studio.pages.dev`).
- **Setup:**
  1. Go to [dash.cloudflare.com](https://dash.cloudflare.com) → **Workers & Pages** → **Create** → **Pages** → **Connect to Git**.
  2. Pick your GitHub repository and branch (`main` or `feat/standalone-pwa`).
  3. Set:
     - **Build command:** `python3 scripts/build_standalone_pwa.py`
     - **Build output directory:** `dist/pwa`
  4. Click **Save and Deploy**. Every future `git push` automatically rebuilds and publishes!

### Option B: GitHub Pages (Built Right Into GitHub)

- **Why choose it:** Everything stays inside your GitHub repo (`https://<YOUR_USERNAME>.github.io/<YOUR_REPO>/`), no extra account needed.
- **Setup:**
  1. In your GitHub repo, go to **Settings → Pages → Build and deployment** and set **Source** to **GitHub Actions**.
  2. Add `.github/workflows/deploy-pwa.yml` that runs `python3 scripts/build_standalone_pwa.py` and uploads `dist/pwa` with `actions/upload-pages-artifact` + `actions/deploy-pages`.
  3. Because `build_standalone_pwa.py` uses relative `./` paths everywhere (`./static/`, `./manifest.json`, `./curriculum.json`, `./sw.js`), it works seamlessly on GitHub Pages subpaths!

---

## 4. Export Niklas's Current Progress & Import on Pixel

1. While your local Python server is running on your PC (`python3 -m src.server`), export Niklas's SQLite progress:
   ```bash
   curl "http://127.0.0.1:8000/api/spelling/export?profile_id=niklas" -o niklas_backup.json
   ```
   *(Or open `http://127.0.0.1:8000/api/spelling/export?all_profiles=1` in your browser and save the file.)*
2. Transfer `niklas_backup.json` to your Pixel (Drive, email, or USB).
3. Open your deployed HTTPS URL in Chrome on Pixel → **Add to Home screen** → open **Spelling Studio**.
4. Tap **⚙️ Settings** → enter your 4-digit Parent PIN (default `1234`) → tap **📥 Import Backup (.json)** and pick `niklas_backup.json`.
5. Also paste your free Gemini API key (from [aistudio.google.com/apikey](https://aistudio.google.com/apikey)) into **BYOK Free Gemini Key** and tap **Test Key** to unlock `📷` Camera & `🎤` Mic.

---

## 5. Optional: Pixel → Home PC Backup Sync

Even while running standalone on Pixel, you can back up Niklas's IndexedDB progress to your Home PC's SQLite database (`data/ai_tutor.db`) + timestamped JSON snapshots (`data/backups/`) anytime:

1. Start the local server on your Home PC (`python3 -m src.server --host 0.0.0.0 --port 8000`)—or expose it over HTTPS with `sudo tailscale serve --bg 8000`.
2. On the Pixel, open **⚙️ Settings (Parental Controls)** → set **Home Backup URL** to your PC's address (e.g., `https://<your-pc>.tailXXXX.ts.net` or `http://192.168.1.50:8000`).
3. Tap **🔄 Sync to Home PC**—the PWA posts Niklas's backup JSON to `POST /api/spelling/backup/sync` (CORS-enabled), saving a timestamped snapshot in `data/backups/` and merging into `data/ai_tutor.db`.

---

## 6. Updating `curriculum.json` Weekly (Ms. Thomas's School Lists)

1. Update `curriculum/grade-1/exercises/spelling-words.json` with the new week's words (or let an automated weekly agent/cron check Ms. Thomas's Gmail messages, update `spelling-words.json`, rebuild, and push!).
2. Rebuild and push:
   ```bash
   python3 scripts/build_standalone_pwa.py
   git add curriculum/grade-1/exercises/spelling-words.json
   git commit -m "Add Week N spelling words"
   git push
   ```
3. Because `sw.js` uses **Network-First with Cache Fallback** for `./curriculum.json`, every installed phone/tablet automatically pulls the new week's words on next launch while keeping all local child progress intact!
4. Parents can also override any individual unit's words directly on their phone via **📖 Learning Guide → 📚 Curriculum Units → ✏️ Edit Words** without waiting for a deploy.
