# StarTrail

**Flight Logbook, Interactive 3D Starmap, Exploration Passport & GPWS Voice Co-Pilot for Star Citizen**

> **Unofficial Project Disclaimer:** This project is unofficial and independent. It is neither endorsed nor supported by Roberts Space Industries or Cloud Imperium Games.

> **WORK IN PROGRESS:** This project is currently a work in progress, i literally had the idea just after the telemetry was dropped.  There's some things i can't do easily as it doesn't give x/y/z co-ords so if it can't work out where you are, you might 'look' like you're in the sun until you get somewhere it knows.  Happy to have people make suggestions etc, but for me this is just a bit of fun.

StarTrail connects read-only to Star Citizen’s native local gRPC Telemetry API (`sc.game.telemetry.v1` on `127.0.0.1:2942`) to record your flights across Stanton, Pyro, and Nyx, plot every Quantum leg and visited body on a zoomable holographic Starmap, graph atmospheric descent profiles, and provide real-time aviation-style GPWS and "Bitching Betty" voice callouts.

---

## Features

* **Starmap (Interactive 3D Holographic Chart & Planetary Globes)**
  * Bundled with **LIVE (`4.10.3`)** and **PTU (`5.0.0`)** catalogs covering 1,800+ locations across **Stanton, Pyro, and Nyx**, with an in-app `LIVE / PTU` switcher, upstream version verification, one-click refresh, and custom `starmap_positions.json` import.
  * Continuous zoom from 60 Gm star-system scale (with asteroid belts like Glaciem Ring, Keeger Belt, Aaron Halo, and Akiro Cluster) down to true-radius 3D latitude/longitude planet globes with Orbital Markers and **3 m/px** local aviation scale.
  * Glowing **Quantum Jump Arcs**, **3D altitude-colored planetary aviation flight tracks** (with ground-track shadow and vertical drop-stems), visited heatmaps, automatic Jump Gate system switching, and an unboxed diegetic flight HUD.
* **Logbook (Flight Recorder & Atmospheric Profiles)**
  * Automatic local SQLite flight recorder logging every sortie: duration, Quantum distance (Gm), sub-light distance (km), landings/takeoffs, Jump Gate transits, peak G, max speed, contracts, and net aUEC delta.
  * Interactive **Radar AGL / Speed / G-Load elevation profile chart** and a **local dead-reckoned top-down flight track** reconstructed from heading × speed.
* **Passport (Verse Exploration Atlas)**
  * Tracks your charted completion percentage across Stanton, Pyro, and Nyx planets, moons, landing zones, stations, and jump points. Click any destination to fly straight to it on the Starmap.
* **Co-Pilot (GPWS & Voice Studio)**
  * Pure Web Audio API cockpit warning tones (*WHOOP-WHOOP* terrain sweep, RWR missile pulse, master caution/warning chimes, QT arrival chime) paired with priority-queued, single-fire edge-triggered voice callouts (and server-side single-tab audio ownership so multiple open tabs never echo).
  * **Per-message configurability (30 individual toggles)** + inline `▶` audition buttons, choice of any installed OS voice, voice personas (*Betty*, *Ship AI*, *Aviator*, *Tones Only*), mission presets (*Standard*, *Combat*, *Hauling*, *Low-Fly*, *Quiet*), and a **GPWS Descent Check (`500 → 10m → Touchdown`)**.
  * **GPWS / Landing:** `1000` → `10m` AGL descending callouts, *Sink Rate*, *Pull Up*, *Too Low, Gear*, *Touchdown*.
  * **Combat & Ship:** *Missile*, *Hull Impact*, 4-quadrant shield alerts (*Front/Rear/Left/Right shield critical*), *Countermeasures Low*, *Over-G*, thermal/power warnings.
  * **Atmosphere & Vitals:** Automatic hazard warnings (*Non-breathable atmosphere*, *Extreme cold/heat*, *Ambient radiation*) when stepping out of a seat or entering hazardous environments, plus O₂ and hydration alerts.
  * **Navigation:** Quantum aligned, pre-exit QT ETA chime (great when alt-tabbed), armistice, jurisdiction, and CrimeStat notifications.

---

## Running on macOS (Offline Development / Simulator)

StarTrail ships with a built-in **20 Hz Flight Simulator** (4 realistic scenarios across Stanton, Pyro, and Nyx PTU) so you can test the Starmap, Logbook, and GPWS Co-Pilot immediately without Star Citizen running:

```bash
./start-startrail.sh
```

Or manually:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m startrail
```

Then open **http://127.0.0.1:8420** and click **Arm Voice** in the top-right bar to enable cockpit voice & GPWS tones.

---

## Moving StarTrail to Your Windows Gaming PC

You have two easy ways to move this project from your MacBook to your Windows PC:

### Option A — Via GitHub (Recommended)
1. Push this folder to a GitHub repository (`.gitignore` already excludes `.venv/` and `user_data/`, keeping your Comms passphrase and personal logs private).
2. On your Windows gaming PC, install **Python 3.11+** from [python.org](https://www.python.org/downloads/) (check **"Add python.exe to PATH"** during install).
3. Clone your repo:
   ```cmd
   git clone https://github.com/<your-username>/<your-repo>.git
   cd <your-repo>
   ```
4. Double-click **`start-startrail.bat`**. On first run it automatically creates `.venv`, installs dependencies (no C++ compiler or `protoc` required — `.proto` bindings are pre-compiled), and opens StarTrail in your browser.

### Option B — Direct Copy / Zip
Copy the project folder to your Windows PC (skip `.venv/` and `user_data/`), install Python 3.11+, and double-click **`start-startrail.bat`**.

---

## Connecting to Live Star Citizen Telemetry (Windows)

1. Launch **Star Citizen** and open **Settings → Comms** (or your telemetry settings panel) to view/generate your local **Telemetry Passphrase**.
   * *(If your build requires enabling the local telemetry server in `user.cfg`, add `server.game.telemetry.enabled = 1` in your `LIVE` or `PTU` folder and restart the game.)*
2. Open StarTrail (`http://127.0.0.1:8420`) and switch to **Setup**.
3. Paste your Comms passphrase into **Comms Passphrase** (host `127.0.0.1`, port `2942`) and click **Save & Connect Live**.
4. Click **Arm Voice** in the top-right corner so your browser allows GPWS & Betty voice alerts while you fly.

### Tip: View the Starmap on Your MacBook or iPad Over Home Wi-Fi!
Run StarTrail on your Windows PC bound to your local LAN:
```cmd
start-startrail.bat --host 0.0.0.0
```
Then open `http://<YOUR-WINDOWS-PC-IP>:8420` from Safari/Chrome on your MacBook or iPad while Star Citizen runs fullscreen on your gaming PC! *(Telemetry remains strictly inside your home network.)*

---

## Credits & Third-Party Data Sources

StarTrail would not be possible without the amazing Star Citizen community data projects and open-source tools below:

* **[Star Citizen Wiki (`starcitizen.tools`)](https://starcitizen.tools/) & [Star Citizen Wiki API (`api.star-citizen.wiki`)](https://api.star-citizen.wiki/)** — Primary source of 3D celestial, station, landing zone, and outpost coordinates (`GET /api/locations/positions`) and official LIVE build version tracking (`GET /api/game-versions`) cached in `data/starmap_live.json` and used as the 3D coordinate base for `data/starmap_ptu.json`. Powered by the open-source **[StarCitizenWiki/scunpacked-data](https://github.com/StarCitizenWiki/scunpacked-data)** and **[octfx/ScDataDumper](https://github.com/octfx/ScDataDumper)** extraction ecosystem.
* **[UEX Corp (`uexcorp.space`)](https://uexcorp.space/) & [UEX Corp Public API v2.0](https://api.uexcorp.space/2.0/)** — Provides live verification of current **LIVE** and **PTU** Star Citizen patch versions (`GET /2.0/game_versions`) as well as supplemental PTU settlement and station metadata (`outposts`, `space_stations`, `cities`) used to enrich `data/starmap_ptu.json` ahead of full DataForge dumps.
* **[Cloud Imperium Games — `cig-oss/sc-stardeck-plugin`](https://github.com/cig-oss/sc-stardeck-plugin)** — Official `sc.game.telemetry.v1` Protocol Buffer definitions (`api.proto` and `types.proto`), included unchanged under the *Star Citizen Developer Terms and Licence*.
* **Typography ([Google Fonts](https://fonts.google.com/))** — `Exo 2`, `Plus Jakarta Sans`, and `IBM Plex Mono`, licensed under the SIL Open Font License 1.1 (with local system fallbacks offline).

---

## Compliance, Privacy & Licensing

StarTrail is built to respect Cloud Imperium Games’ **Star Citizen Developer Terms and Licence** (`LICENSES/LicenseRef-StarCitizen-Developer-Terms.txt`):

* **Free & Non-Commercial:** StarTrail is free, open-source, ad-free, and non-commercial.
* **Read-Only Telemetry (Section 4):** StarTrail only reads telemetry to render displays and play advisory audio callouts. Telemetry updates **never** trigger gameplay actions automatically.
* **Local-Only Data & Privacy (Section 5):** Your Comms passphrase (`user_data/config.json`) and recorded flight history (`user_data/startrail.db`) never leave your local machine/LAN. Nothing is uploaded, tracked, or pooled. You can export your data as JSON or permanently wipe all local records at any time from **Setup → Wipe Local Logbook** (or by deleting `user_data/`).
* **No CIG Artwork or Trademarks (Section 3):** StarTrail uses its own name, styling, and original geometric SVG graphics. No Star Citizen game artwork, UI icons, manufacturer logos, or proprietary fonts are included.
* **Licences:** Original StarTrail code is licensed under MIT (`LICENSE`). CIG’s unchanged `.proto` files (`proto/sc/game/telemetry/v1/`) and compiled bindings (`startrail/proto/sc/`) remain licensed directly from RSI under `LICENSES/LicenseRef-StarCitizen-Developer-Terms.txt`. See `NOTICE` for full attributions.
