# AeroClick ✨

![AeroClick](preview.png)

A glossy, bubbly **Frutiger Aero** autoclicker + key holder (sky gradients, glass panels, floating bubbles, a big shiny orb button).

## Download

From the [latest release](https://github.com/heccfluffin/aero-autoclicker/releases/latest), no install needed:
- **AeroClick.exe**: a single file. Takes a few seconds to start (a splash screen shows while it unpacks).
- **AeroClick-portable.zip**: unzip and run `AeroClick\AeroClick.exe`. Starts almost instantly; keep the folder together.

## Run from source

```
pip install -r requirements.txt
python aero_clicker.py
```

On Windows you can also just double-click `run_windows.bat`.

### Making `AeroClick.exe`

On Windows (with Python from python.org installed), double-click **`build_exe.bat`**.
After a minute or two you get `dist\AeroClick.exe`, a single portable file with the orb icon.

Or let GitHub do it: every push to `main` builds the exe (Actions tab → run → Artifacts), and pushing
a version tag publishes a Release with the exe attached:

```
git tag v1.0.1 && git push origin v1.0.1
```

## What it does

**Clicker tab**
- Interval in h / m / s / ms (shows live CPS), plus optional random ± jitter
- **Turbo ⚡** for silly speeds: batches clicks to reach thousands per second (most apps can't keep up, but it's fun)
- Left / Middle / Right button, single or double click
- Run forever or stop after N clicks
- Click at the cursor, or at a fixed X/Y (**Pick** gives you 3 seconds to hover the spot)
- Hotkey (default **F6**): any key, Mouse 4 / Mouse 5 / middle click, or a combo like **Ctrl + Shift + F6** in **Toggle** mode (tap to start/stop) or **Hold** mode (clicks only while you hold it)

**Key Hold tab**
- Hold a keyboard key (or a combo like **Shift + W**) **or** a mouse button (LMB/RMB/MMB) down until you stop it: AFK walking, sprinting, mining...
- Or **Spam** it at an interval
- Its own hotkey (default **F7**), also Toggle or Hold

**Settings**
- **System tray icon** with start/stop controls (turns green while something's running); choose whether × hides to the tray or quits
- **Start with Windows** (opens quietly in the tray)
- **Auto-update**: a green Update button appears when a new release is out; one click downloads it, swaps it in and restarts
- Always on top, hide on start, floating-bubble animation on/off
- On Windows, side-button hotkeys don't also trigger Back/Forward in your browser
- Start delay, **panic key** (default **F8**, stops everything and releases held keys), window opacity
- Reset to defaults. Everything autosaves to `~/.aeroclick.json`

Click any key button (F6, W, ...) and press a new key, combo or mouse button to rebind it (Esc cancels).
Hold modifiers first for a combo; press and release a lone modifier (e.g. Right Shift) to bind just that.
The clicker never clicks on AeroClick's own window, so you can always stop it with the orb.

## Platform notes
- **Windows**: works out of the box.
- **macOS**: give your terminal / Python *Accessibility* and *Input Monitoring* permission (System Settings → Privacy & Security).
- **Linux**: works on X11. Pure Wayland sessions block global input hooks, so use an X11 session (or XWayland apps only).
- Icon and splash art are drawn by the app's own painting code: `python tools/make_assets.py` regenerates them.
- Some games with anti-cheat ignore synthetic input or ban autoclickers. Check the rules before using it online!
