# ShiftCue Radar

[简体中文](README.zh-CN.md) · [Windows releases](https://github.com/ZerothQAQ/ShiftCueRadar/releases/latest)

A floating radar for authorized Deadlock observers and production crews. Keep the game camera under manual control while watching for nearby opponents, verified damage, kills and potential team fights.

## Demo

Watch the right side of the radar as the skirmish ends in a kill. The radar and spectator view below are cropped from the same nine seconds of the recording.

[![ShiftCue flags a fight, then a kill on the right while combat continues in the center](docs/shiftcue-demo.webp)](https://github.com/ZerothQAQ/ShiftCueRadar/releases/download/v0.3.0/ShiftCue-Radar-v0.3.0-Demo.mp4)

**[Download the full recording](https://github.com/ZerothQAQ/ShiftCueRadar/releases/download/v0.3.0/ShiftCue-Radar-v0.3.0-Demo.mp4)** · 1 min 57 sec · 1080p60 · 153 MB

Skip to **01:20** for the radar alongside live gameplay, or **01:33** for the exchange shown above. The full recording starts with setup and match selection.

## Interface

| Spectator radar | Settings |
| --- | --- |
| ![Fight marked on the left side](docs/radar-en.png) | ![Screenshot and language controls](docs/settings-en.png) |

## Get started

1. Download **Win64-en-US** or **Win64-zh-CN** from Releases. Extract the entire archive to a writable folder on Windows 11 x64. Keep the executable, FFmpeg and the internal folder together.
2. Try **04** for a simulated minimap or **05** for a short offline fight replay. Both work without launching Deadlock.
3. To observe live, use a borderless or windowed game with the default minimap visible and normal playback speed. Start **02**, then enter the same public 6v6 match ID. Check the match yourself when changing games.
4. Click the **gear at bottom left** to change language or enable **Allow screenshots and recording**. Changes take effect immediately. Language is saved per edition. The capture switch resets to off when launched normally.

### Capture and hotkeys

**Snap** or **Ctrl+Alt+S** saves the visible panel as a PNG under `screenshots` next to the program, even with system capture disabled. The panel may include a match code and game minimap. For a screenshot of both game and panel, turn on system capture before pressing **Win+Shift+S**. Desktop recording may now include the panel. Turn it off before going live.

The default asks Windows to exclude the radar from capture. A yellow **Recordable** label means the panel may be captured. External capture devices and other capture paths can behave differently. Use game capture targeting only the game and check a test recording before a show.

Drag the radar to move it. **Ctrl+Alt+L** toggles click-through, **Ctrl+Alt+H** hides or shows the panel. Unlock before changing settings. The footer shows the active shortcuts if the defaults were taken. Run one radar instance at a time.

## Modes and signals

| Launcher | Behavior |
| --- | --- |
| 01 | Local minimap detection. Opening the EXE directly also selects this mode. |
| 02 | Public broadcast aligned to the game clock, with local minimap fallback and automatic retry. |
| 03 | Public broadcast only. Its time may differ from the visible game. |
| 04 | Synthetic minimap demonstration at 5 Hz. No player footage. |
| 05 | Offline damage and kill replay. Watch the left side at 20:11 and 20:14. |
| 06 | Offline forecast replay. A center alert at 35:45 precedes a 3v3 at 35:53. |
| 07 | Mode 02 with local JSONL event logging, about 24 MB per run. |

Dashed rings indicate proximity. Health loss alone cannot identify the attacker. A red fight ring requires a verified enemy damage event. The pink cross distinguishes a confirmed kill from an inferred death by its label. Yellow corners identify an area where a team fight may develop. Forecasts are uncertain. They do not control the game.

Broadcast modes consult [active matches](https://api.deadlock-api.com/v1/matches/active) and [public broadcast URLs](https://api.deadlock-api.com/v1/matches/live/urls). Only the selected game is retried, after 10, 20, 40 and then 60 seconds. Rate limits can extend the wait.

**Request feed in 0.3.1** appears at the bottom of modes 02, 03 and 07 when a listed 6v6 match has an open spectator slot but no broadcast URL. Disable click-through first. Click only if authorized to spectate. The radar rechecks the match and prefers any newly listed feed. If needed, the API can join once as a spectator, which may use one slot. Manual requests have a ten-minute cooldown per process. Automatic retries only look for existing feeds.

**Reading clock** means the game clock has not advanced reliably across multiple readings. Keep the clock and default minimap visible at normal speed. Map-only mode cannot confirm damage.

### Data and source

Only the game window is used for local minimap and clock detection. No game injection or automated camera control. Images stay on the machine. Explicit snapshots save the rendered panel. Language and optional event logs live under `%LOCALAPPDATA%\ShiftCue`. Live broadcast modes contact the Deadlock API. Optional UDP output is restricted to localhost.

For source builds use 64-bit Windows, Python 3.12 with Tk and a trusted x64 FFmpeg build with the `gfxcapture` filter beside `app2.py`. For Chinese text install Microsoft YaHei. The English interface uses Segoe UI.

```powershell
python -m pip install -r requirements.txt
python -m unittest discover
python app2.py --lang en --demo
python app2.py --lang zh --sync
python package_windows.py --ffmpeg .\ffmpeg.exe --licenses .\licenses --out .\out
```

Supply matching third-party notices when packaging. See [third-party components](THIRD_PARTY.md). The repository includes inference weights and short event examples. Full training corpora, personal recordings, screenshots from live games and local logs are excluded. This independent spectator utility is not an official Valve product. Confirm tournament permissions before use.
