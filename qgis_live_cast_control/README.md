# QGIS Live Cast & Control

Developed for mutual screen monitoring and control between instructors and trainees in the same physical classroom during QGIS training.

Low-latency LAN screen broadcaster, viewer, cursor magnifier, and permission-based remote control embedded directly inside QGIS (QGIS 3 & QGIS 4, Windows / Linux / macOS).

Repository: https://github.com/deboyy/qgis-live-cast-control

## Features
- **Zero External Dependencies:** Built solely with Python standard library and PyQt5/PyQt6 bundled with QGIS.
- **Flexible Capture Sources:** Full Screen, QGIS Window Only (including menus and attribute tables), Custom Screen Region, or Application Window (Windows).
- **Cursor Magnifier:** Dedicated zoom window (`1.0x`–`4.0x`) locked dead-center on the broadcaster's cursor.
- **Permission-Based Remote Control:** Viewers can request mouse control (`click`, `drag`, `scroll`) with HiDPI/Retina coordinate accuracy across Windows, macOS, and Linux X11.
- **Built-In LAN Security:** Auto-generated Session PIN (`X-Cast-Pin`), LAN-only private subnet filtering, input rate limiting, and one-click permission revocation.
- **Smart Networking:** Automatic port fallback (`80`, `8080`–`8765`), multi-subnet UDP auto-discovery, IP history, auto-reconnect, and frame deduplication to minimize classroom bandwidth.

## Installation
1. Download `qgis_live_cast_control.zip` from [Releases](https://github.com/deboyy/qgis-live-cast-control/releases) or install directly from the official **QGIS Plugin Manager**.
2. In QGIS, open **Plugins > Manage and Install Plugins > Install from ZIP** and select `qgis_live_cast_control.zip`.

## Quick Start
1. Click **QGIS Live Cast & Control** on the toolbar or under **Plugins > QGIS Live Cast & Control**.
2. **Broadcaster:** Switch to the **Broadcaster** tab, pick a capture source and quality preset, and click **Start Broadcast**. Share the IP, Port, and PIN (or click **Copy Info**).
3. **Viewer:** In the **Viewer** tab (host IP and port auto-fill on broadcast-enabled LANs), enter the PIN if required, and click **Connect**. Double-click the video canvas to expand, click **Magnifier** for close-up tracking, or toggle **Remote Control** to request mouse control.

## Acknowledgments
Developed with AI-assisted coding and architectural guidance by **Google Gemini**.
