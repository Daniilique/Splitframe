# UltraDisplay

Use an Android tablet as a second monitor for a Windows PC, over USB or Wi-Fi.
This is a personal project modeled on SuperDisplay. Touch controls the PC's mouse, a stylus works as a Windows Ink pen with pressure and tilt, the tablet's keyboard types on the PC, and the PC's sound plays on the tablet.

```
 Windows PC                                              Android tablet
 ┌──────────────────────────────────────────┐            ┌──────────────────────────┐
 │ Virtual Display Driver  (extra monitor)  │            │ UltraDisplay app         │
 │        │                                 │   TCP      │  MediaCodec H.264 decode │
 │ ffmpeg ddagrab → H.264 (NVENC/QSV/AMF/MF)│ ─────────► │  (low-latency mode)      │
 │        │ FLV pipe                        │ USB: adb   │  → fullscreen Surface    │
 │ WASAPI loopback → PCM ───────────────────│ ─────────► │ AudioTrack (low latency) │
 │ host/ultradisplay_host.py                │ reverse    │                          │
 │   SendInput ◄─────────── mouse events ───│ ◄───────── │ touch → mouse gestures   │
 │   synthetic pen ◄──────── pen events ────│ ◄───────── │ stylus: pressure, tilt…  │
 │   SendInput ◄───────────── keys / text ──│ ◄───────── │ hardware + on-screen kbd │
 └──────────────────────────────────────────┘ or Wi-Fi   └──────────────────────────┘
```

## Set up the Windows PC (once)

### Option A: installer (recommended)

Copy the `host` folder to the PC (or the whole project) and double-click **`host\install.cmd`**. It will:

- **Install tools:** installs Python 3, FFmpeg (full build) and adb with winget if they're missing, and checks that FFmpeg has `ddagrab`.
- **Virtual Display Driver:** if it isn't installed, the installer downloads the project's *Virtual Driver Control* app and opens it.
  Click **Install** there. The driver has no documented silent install.
- **Host:** copies the host to `%LOCALAPPDATA%\UltraDisplay` and adds a **Start-menu shortcut, "UltraDisplay Host"**.
- **Firewall:** opens TCP 8790 and UDP 8791 on private networks and allows Python itself, so Windows' firewall prompt doesn't appear.
  It also warns if your network is set to *Public*.
- **Driver settings:** lets your user edit the driver's settings, so automatic resolution changes never need administrator rights.

Windows asks for administrator permission once. Re-running the installer is safe and updates the host.

```
host\install.cmd -AutoStart     also start the host (minimized) when you sign in
host\install.cmd -Uninstall     remove the host, shortcuts and firewall rules (tools and driver stay)
```

**Changing host options.** Edit `%LOCALAPPDATA%\UltraDisplay\UltraDisplay Host.cmd` and add options after `%*`, for example `--output 2`.

### Option B: manual

1. **Virtual monitor.** Install the open-source [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver).
   It adds a monitor that Windows treats as real. In *Settings → System → Display*, place it next to your main screen.
   You don't need to set its resolution: the host does that whenever the tablet connects (see below).
   *Optional:* skip the driver and use `--output 0` to mirror your main screen instead.
2. **ffmpeg.** Use a full build with `ddagrab` (ffmpeg 6.0 or newer), for example `winget install Gyan.FFmpeg`.
3. **Python 3.8+.** Get it from python.org or run `winget install Python.Python.3.12`. No extra packages are needed.
4. **adb (for USB).** Get it from [Android platform-tools](https://developer.android.com/tools/releases/platform-tools) and put it on PATH.
   Turn on *USB debugging* on the tablet and accept the prompt when you plug it in.

## Install the app on the tablet

**Releases:** the repo's **Releases** page has an APK (`UltraDisplay-<version>.apk`) and a ready-to-run Windows host (`UltraDisplay-host-<version>.zip`) for each version.
In the host zip, run `host\install.cmd`.

To publish a release, push a version tag. The **Release** workflow builds both files and attaches them, with notes generated from the commits:

```
git tag v0.2.0
git push origin v0.2.0
```

- Tags with a suffix, such as `v0.2.0-beta1`, become pre-releases.
- The tag also sets the app's version: `v1.2.3` becomes version 1.2.3, with version code 10203. Use a higher version each time, or Android won't install the new APK over the old one.
- Running the workflow by hand is a dry run: it builds the files and keeps them for 7 days but publishes nothing.

**Prebuilt APK:** every push to `main` that changes the app builds it on GitHub Actions.
Open the repo's **Actions** tab, then the latest **Android APK** run, and download the `UltraDisplay-<commit>` artifact.
Install `UltraDisplay-<commit>-release.apk` (smaller and faster than the debug build).
You can also start a build by hand with **Run workflow**.

All builds, on CI or locally, are signed with the same project key, `android/app/debug.keystore`.
This key is committed on purpose: a CI build can be installed over a local one, and the other way round, without uninstalling.
It's a debug-grade key, so don't use it to publish the app.

**Build it yourself:**

```
cd android
./gradlew assembleDebug          # Windows: gradlew.bat assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

## Use it

Start **UltraDisplay Host** from the Start menu (installer), or run it yourself:

```
python host\ultradisplay_host.py --list-outputs   # shows each monitor's index, size and position
python host\ultradisplay_host.py --output 1        # stream the virtual monitor
```

- **USB:** open the app and tap **USB cable**. The host runs `adb reverse` for you.
- **Wi-Fi:** PCs running the host on the same network appear in the app's list on their own. Tap one to connect.
  - The app searches each time its connection screen opens. **Scan again** repeats the search.
  - If your PC isn't listed, type the IP address the host prints under *Manual address*.
  - The first time, allow Python through the Windows Firewall, with *Private networks* ticked.

### Settings

Tap **Settings** on the app's connection screen. The tablet sends these settings to the PC each time it connects, so changes apply from the next connection.

| Setting | Choices | Notes |
|---|---|---|
| Orientation | Landscape, Portrait, Auto-rotate | See *Portrait* below. |
| Frame rate | Auto, 30, 60, 90, 120 fps | Going above the tablet's refresh rate doesn't help. The settings screen shows that rate. |
| Video quality | Auto, 5–80 Mbit/s | 20–50 Mbit/s for USB or 5 GHz Wi-Fi. 5–10 Mbit/s for busy or 2.4 GHz Wi-Fi. |
| Sound | On/off | Plays the PC's sound on the tablet. |
| Stats overlay | On/off | Shows live stats in the top-left corner. Takes effect when you return to the display. |

*Auto* uses the host's `--fps` and `--bitrate`, which default to 60 fps and 20 Mbit/s.
When you pick a frame rate, the virtual monitor's refresh rate is set to match it, or to the closest rate above it.

### Portrait

With **Portrait**, the PC's virtual monitor becomes tall, for example 1600×2560, which suits documents, code and chat.
- **The PC gets a portrait monitor in one of two ways:**
  1. **Native portrait mode (preferred).** The host adds the portrait resolution, for example 1600×2560, to the driver and switches to it, the same way it does for landscape.
  2. **Rotation fallback.** If the driver doesn't offer a native portrait mode, the host uses the landscape mode, for example 2560×1600, and rotates it to portrait in Windows.
     Windows' Desktop Duplication delivers a rotated monitor's picture sideways, so the host turns it upright before encoding. Touch and pen need no adjustment.
     The rotation step runs on the CPU, so `--zero-copy` is ignored while rotated.
- **When each one is used.** The host checks each option with Windows (`CDS_TEST`) before applying it.
  The first portrait connection may take up to 15 seconds while the host waits to see whether the driver picks up the new mode. After that the host remembers, so later connections switch straight away.
  `--portrait native` or `--portrait rotate` forces one method.
- **Monitors you rotate yourself.** If you rotate the monitor in Windows Display settings, the host notices and turns the picture upright too.
- **Auto-rotate.** The tablet follows how you hold it and respects its rotation lock.
  When you turn the tablet, it waits until it has settled, then reconnects in about a second. The PC then switches the virtual monitor between landscape and portrait.
- **Arranging the monitor.** The first time you use portrait, open *Settings → System → Display* in Windows and drag the now-tall monitor to where it sits on your desk.

### Stats overlay

Turn on *Show stats* in Settings to see:

```
60 fps   18.4 Mbit/s   2560×1600
latency 21 ms  (network 9 · decode 12)   max 34
ping 3 ms
```

- **fps** counts frames actually shown on the tablet. **Mbit/s** is the video data received. Both are measured over the last second.
- **latency** runs from the moment the PC finishes encoding a frame to the moment the tablet displays it. **max** is the worst frame in the last second.
  - **network** covers transfer plus any queueing, from the PC to the tablet.
  - **decode** is the tablet's hardware decoder, from the frame's arrival to it being shown.
  - Screen capture and encoding on the PC, usually a few ms, happen before the PC's timestamp, so they aren't included.
- **ping** is the round trip over the connection.

**How it's measured.** The PC and tablet clocks aren't synchronized, so the app pings the host once a second.
It estimates the offset between the two clocks from the replies, NTP-style, and trusts the reply with the shortest round trip.
For about the first second the overlay shows "syncing clocks…".

**Using it to diagnose problems:**
- High **network** latency, or a **ping** that jumps around, points to Wi-Fi as the bottleneck. Lower the bitrate or use USB.
- **fps** below your setting while network latency stays low usually means the PC can't capture or encode that fast.
  Try a lower frame rate, or run the host with `-v` to see which encoder it uses.

### Automatic resolution

When the tablet connects, the host switches the virtual monitor to the tablet's native resolution, for example 2560×1600.
- If the driver doesn't offer that mode yet, the host adds it to `C:\VirtualDisplayDriver\vdd_settings.xml`.
  The first time, it backs up the original as `vdd_settings.xml.ultradisplay.bak`.
  It then tells the driver to reload and waits for the new mode.
- After that the mode is known, so later connections switch instantly.

**Safety check.** The host only changes the resolution of a monitor that looks like a virtual display and isn't the primary screen.
A wrong `--output` can't resize your real monitor. `--list-outputs` marks which outputs are virtual or primary.

**Admin rights.** Editing the driver's settings may need administrator rights. Run the host as administrator once per new tablet, or add the resolution in the driver's settings yourself.

### Sound

Whatever the PC plays on its default output device also plays on the tablet.
- **No extra setup.** The host captures the sound itself (WASAPI loopback), so you don't need "Stereo Mix" or a virtual audio cable.
- **Untick to turn it off.** Untick *Play the PC's sound on this tablet* in the app's Settings, or start the host with `--no-audio`.
- **Volume.** The tablet's volume buttons control the volume while connected.
- **Sound plays in both places.** It keeps playing on the PC too. Mute the PC's speakers yourself if you only want it on the tablet.
- **Changing output devices.** If you plug in headphones or change the default output, the host follows the new device within a second.

**Bandwidth and sync.** Audio is sent uncompressed (about 3 Mbit/s), which avoids encoding delay.
If the network stalls, the tablet drops old audio rather than falling behind, so sound stays in sync with the picture.

### Touch gestures

| Gesture on the tablet | What the PC sees |
|---|---|
| Tap | Left click (tap twice for a double-click) |
| Drag with one finger | Left-button drag (select text, move windows) |
| Long press | Right click |
| Drag with two fingers | Scroll, vertical and horizontal |
| Tap with two fingers | Right click |
| Tap with three fingers | Opens or closes the on-screen keyboard |

### Keyboard

**Hardware keyboards** (Bluetooth or USB on the tablet) work like a keyboard plugged into the PC.
- Every key goes through, including Ctrl/Alt/Win shortcuts, F-keys, arrows and keys you hold down.
- Set the tablet's physical-keyboard layout to *English (US)* (Android Settings → System → Keyboard → Physical keyboard).
  Choose your real layout in Windows instead, so the layout isn't applied twice.
- Android keeps a few system shortcuts for itself and doesn't pass them to apps. Which ones depends on the tablet, for example Alt+Tab or Meta+Tab.

**The on-screen keyboard** opens with a **three-finger tap**.
- Text is typed as Unicode, so accents, other alphabets and emoji arrive exactly as typed, whatever the PC's layout.
- Some games and remote-desktop apps ignore Unicode typing. Use a hardware keyboard for those.
- A key bar at the top of the screen adds **Esc, Tab, Ctrl, Alt, Win, Shift, arrows and Del**.
  Ctrl, Alt, Win and Shift are sticky: tap Ctrl, then type `c`, to send Ctrl+C.
- **✕** closes the keyboard and the key bar.

**Stuck keys.** Keys can't stay stuck on the PC. Any key still held is released when the tablet disconnects or the app loses focus.

### Stylus

A stylus (S Pen, USI pen and similar) is passed to Windows as a real **Windows Ink pen** (Windows 10 1809 or later):

- **Pressure** has 1024 levels and works in Krita, Photoshop, Clip Studio, OneNote, Whiteboard, Xournal++ and other apps.
- **Tilt** is sent when the tablet reports it.
- **Hover** moves the cursor before the pen touches, on tablets that report hover.
- **Barrel button + touch** acts as a right click.
- **Eraser end** is sent as the eraser, on pens that have one.

**Palm rejection.** Finger touches are ignored while the pen is near the screen and for half a second after it leaves.

On older Windows the pen falls back to a plain mouse with no pressure. In Photoshop, turn on *Preferences → Technology Previews → Use Windows Ink* or use WinTab-to-Ink settings if pressure doesn't register.

Windows blocks input into apps running as administrator (Task Manager, installers) unless the host also runs as administrator.
`--no-input` makes the tablet display only.

Press Back on the tablet to disconnect. The app reconnects on its own if the host restarts.

### Host options

| Option | Default | Notes |
|---|---|---|
| `--output N` | `1` | Index of the monitor to capture and control. See `--list-outputs`. |
| `--list-outputs` | | Prints the monitors on the main GPU and exits. |
| `--no-audio` | | Doesn't send the PC's sound. |
| `--no-input` | | Ignores touch, pen and keyboard input from the tablet. |
| `--no-auto-resolution` | | Keeps the virtual monitor's resolution as it is. |
| `--portrait` | `auto` | Portrait method: `auto` (native, else rotate), `native` or `rotate`. |
| `--resize-any-monitor` | | Turns off the virtual-display safety check, for other virtual monitor drivers. |
| `--vdd-settings PATH` | `C:\VirtualDisplayDriver\vdd_settings.xml` | Virtual Display Driver settings file. |
| `--fps` | `60` | The default when the app's frame rate is set to *Auto*. |
| `--bitrate` | `20M` | The default when the app's video quality is set to *Auto*. |
| `--encoder` | `auto` | Tries `h264_nvenc`, then `h264_qsv`, `h264_amf`, `h264_mf` and `libx264`, in that order. |
| `--zero-copy` | off | Passes GPU frames straight to NVENC, AMF or QSV with no CPU copy. Experimental. |
| `--no-mouse` | | Hides the cursor in the stream. |
| `--test-pattern` | | Streams a test image. Works on macOS and Linux too, for testing the app without Windows. |
| `--no-discovery` | | Don't answer the app's Wi-Fi search. |
| `--discovery-port` | `--port` + 1 (`8791`) | UDP port for the Wi-Fi search. |
| `-v` | | Prints the ffmpeg command line and fps stats. |

## Protocol

**Discovery.** The app broadcasts the UDP datagram `ULTRADISPLAY?` to port 8791.
It sends it to both 255.255.255.255 and the subnet's own broadcast address, because a VPN can capture the first.
Each host replies with `{"service":"ultradisplay","name":"<PC name>","port":8790,"version":1}`.

**Stream:**

Host → client packets use types 1 and 2 for H.264, types 3 and 4 for audio, and types 5 and 6 for stats:
- **3** is the audio format, as JSON: `{"rate":48000,"channels":2,"format":"f32"}`.
- **4** is PCM audio data.
- **5** is a frame timestamp, sent just before each frame: `u64` host milliseconds.
- **6** is a pong: `u32` echoed client time, then `u64` host milliseconds.
- The hello message's `"audio": true` asks the host for audio.


1. The client sends one JSON line: `{"width":2560,"height":1600,"dpi":320,"name":"...","audio":true,"fps":60,"bitrate":20000000}`.
   For `fps` and `bitrate`, 0 means the host's default is used.
   After that, it sends input messages: a type byte, then a payload whose size depends on the type.
   - `1 MOVE u16 x, u16 y`: the position, on a 0–65535 scale across the monitor
   - `2 BUTTON u8 button, u8 down, pad`: button 0 is left, 1 is right, 2 is middle
   - `3 WHEEL i16 vertical, i16 horizontal`: 120 is one notch
   - `4 PEN u16 x, u16 y, u16 pressure, i8 tiltX, i8 tiltY, u8 flags` (10 bytes): the flags mark contact, barrel button, eraser and in range
   - `5 KEY u16 virtual-key, u8 down, u8 flags`: flag bit 0 marks an extended key
   - `6 CHAR u16 UTF-16 unit, pad`: typed with `KEYEVENTF_UNICODE`
   - `7 PING u32 client milliseconds`: sent once a second, and answered with a type-6 pong
2. The host then sends packets in a loop: `u8 type | u8 flags | u32 BE length | payload`.
   - type `1` is SPS/PPS, type `2` is one access unit.
   - flags bit 0 marks a keyframe.
   - The payload is Annex-B H.264.

ffmpeg's output is read as FLV, so each frame's boundary is known as soon as the frame is encoded. A raw H.264 stream would add one frame of latency.

## Development checks

Three GitHub Actions workflows run on every push:
- **Android APK** builds the app.
- **Windows host** checks the host:
  - lints it with `ruff`;
  - runs the unit tests on Python 3.8, the oldest supported version, and on Windows;
  - on a real Windows runner, checks the Windows struct layouts and calls the real DXGI and display APIs;
  - runs a streaming smoke test against the real host;
  - checks that `install.ps1` parses in Windows PowerShell 5.1.
- **Release** publishes a release when you push a version tag.

To run the host checks locally:

```
python -m unittest discover -s host/tests      # unit tests (standard library only)
python host/tests/smoke_stream.py              # end-to-end: needs ffmpeg
ruff check host                                # lint (pip install ruff)
```

## Troubleshooting

- **"The driver didn't pick up WxH".** The resolution was added to the settings, but the driver reload didn't apply it.
  Disable and re-enable the virtual display in Device Manager (or reboot) once, then reconnect.
- **Black screen or the wrong monitor.** Run `--list-outputs` and pick the matching `--output`.
- **Taps land in the wrong place.** The picture and the touches use the same `--output`, so check that it is the virtual monitor. If you change the monitor layout, reconnect from the tablet.
- **"No working H.264 encoder".** Your ffmpeg build lacks the encoders. Install the gyan.dev *full* build.
- **PC not found on Wi-Fi.**
  - The tablet and PC must be on the same network.
  - Windows must treat that network as *Private* and allow Python through the firewall on private networks.
  - Guest networks and routers with "AP/client isolation" block discovery and the stream itself. Use USB or a different network.
- **No sound.** Check that the PC is actually playing through its *default* output device. Then check that *Play the PC's sound* is ticked in the app.
  If the host keeps logging "Audio: … retrying", the output device may use an unusual format. Formats other than 32-bit float and 16-bit PCM aren't supported yet.
- **Lag over Wi-Fi.** Use 5 GHz Wi-Fi, lower *Video quality* in the app's Settings, or use USB.
