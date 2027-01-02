<p align="center">
  <img src="docs/images/logo.svg" width="96" height="96" alt="Splitframe's icon: a PC monitor with a tablet beside it">
</p>

<h1 align="center">Splitframe</h1>

<p align="center">
  <b>Turn an Android tablet into a second monitor for a Windows PC, Mac or Linux PC</b><br>
  over USB or Wi-Fi, with touch, pen pressure, keyboard and sound
</p>

<p align="center">
  <a href="https://github.com/Daniilique/Splitframe/releases/latest"><img src="https://img.shields.io/github/v/release/Daniilique/Splitframe?style=flat-square&color=D7182A&label=release" alt="Latest release"></a>
  <a href="https://github.com/Daniilique/Splitframe/actions/workflows/host.yml"><img src="https://img.shields.io/github/actions/workflow/status/Daniilique/Splitframe/host.yml?branch=main&style=flat-square&label=windows%20host" alt="Windows host checks"></a>
  <a href="https://github.com/Daniilique/Splitframe/actions/workflows/android.yml"><img src="https://img.shields.io/github/actions/workflow/status/Daniilique/Splitframe/android.yml?branch=main&style=flat-square&label=android%20app" alt="Android app build"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-D7182A?style=flat-square" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Mac%20%26%20Linux-experimental-lightgrey?style=flat-square" alt="Mac and Linux: experimental">
  <img src="https://img.shields.io/badge/Android-8.0%2B-3DDC84?style=flat-square" alt="Android 8.0 and newer">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-lightgrey?style=flat-square" alt="MIT License"></a>
</p>

<p align="center">
  <a href="https://github.com/Daniilique/Splitframe/releases/latest"><b>⬇ Download</b></a> ·
  <a href="#install">Install</a> ·
  <a href="#use-it">Use it</a> ·
  <a href="#how-its-built">How it's built</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="#troubleshooting">Troubleshooting</a> ·
  <a href="#changelog">Changelog</a>
</p>

<p align="center">
  <img src="docs/images/app-connect.png" width="720" alt="The tablet app's connect screen in the dark theme, in two columns: on the left a card for a paired PC found on Wi-Fi with a red Connect button beside its name, and under it the list of touch gestures; on the right rows for a USB cable and for entering an address, and a summary of the stream settings">
</p>

A personal project modeled on SuperDisplay, called **UltraDisplay** until version 0.5.0. Download the Windows setup from the [latest release](https://github.com/Daniilique/Splitframe/releases/latest), run it, and the tablet gets the app straight from the PC, by QR code or over the USB cable. There's also a version for [Mac](#mac-experimental) and one for [Linux](#linux-experimental); both are experimental. In this README, "the PC" means whichever computer you use.

## Highlights

- **A real extra monitor.** The PC gets another monitor at the tablet's own resolution, in landscape or portrait. (On Windows a virtual display driver adds it; without the driver, the tablet mirrors your screen.)
- **Low delay.** The PC encodes on its graphics chip (NVIDIA NVENC, Intel Quick Sync or AMD AMF), and the tablet decodes in low-latency mode with Wi-Fi power saving off. If the network can't keep up, the PC lowers the video quality by itself, and raises it again when it can; if the tablet can't decode that fast, it sends fewer frames. It skips ahead rather than letting the delay grow. The stats overlay shows the frame rate and the delay.
- **Touch, pen and keyboard.** Touch drives the mouse with tap, drag, right-click and two-finger scroll. A stylus works as a drawing pen with pressure, tilt, hover and palm rejection. The tablet's keyboard types on the PC.
- **Sound.** The PC's sound plays on the tablet.
- **Shared clipboard.** Copy text on the PC and paste it on the tablet, or the other way round.
- **One setup, no accounts.** A single installer for the PC; the tablet finds the PC on Wi-Fi by itself. No cloud, no sign-in, nothing leaves your network.
- **Encrypted and paired.** Everything between the PC and the tablet is encrypted. A new tablet pairs once: over USB by itself, over Wi-Fi when you allow it on the PC after checking that both show the same code.
- **Refined noir.** Calm dark cards with red kept for the one thing to tap. Dark by default, with a light "paper" theme.
- **Quiet on the PC.** It runs as an icon next to the clock, with a status page and Windows notifications.

```
 Windows PC                                              Android tablet
 ┌──────────────────────────────────────────┐            ┌──────────────────────────┐
 │ Virtual Display Driver  (extra monitor)  │            │ Splitframe app           │
 │        │                                 │   TCP      │  MediaCodec H.264 decode │
 │ ffmpeg ddagrab → H.264 (NVENC/QSV/AMF/MF)│ ─────────► │  (low-latency mode)      │
 │        │ FLV pipe                        │ USB: adb   │  → fullscreen Surface    │
 │ WASAPI loopback → PCM ───────────────────│ ─────────► │ AudioTrack (low latency) │
 │ host/splitframe_host.py                │ reverse    │                          │
 │   SendInput ◄─────────── mouse events ───│ ◄───────── │ touch → mouse gestures   │
 │   synthetic pen ◄──────── pen events ────│ ◄───────── │ stylus: pressure, tilt…  │
 │   SendInput ◄───────────── keys / text ──│ ◄───────── │ hardware + on-screen kbd │
 └──────────────────────────────────────────┘ or Wi-Fi   └──────────────────────────┘
```

## How it's built

| Part | What it is |
|---|---|
| **Windows host** ([host/splitframe_host.py](host/splitframe_host.py)) | Python standard library only (~2,600 lines). Win32 through `ctypes`: `SendInput` for the mouse and keyboard, the synthetic pointer API for the pen, `Shell_NotifyIcon` for the tray icon. FFmpeg captures with Desktop Duplication (`ddagrab`) and encodes H.264. Sound comes from WASAPI loopback. |
| **Linux part** ([host/splitframe_linux.py](host/splitframe_linux.py)) | Used by the same host on Linux. The desktop's portals add the virtual monitor and take the touches and keys; PyGObject and GStreamer read the picture from PipeWire, and FFmpeg encodes it (VAAPI or `libx264`). |
| **Mac part** ([host/splitframe_mac.py](host/splitframe_mac.py), [host/mac/](host/mac)) | Used by the same host on a Mac. A small helper in Swift adds the virtual monitor, captures the picture and the sound with ScreenCaptureKit, takes the touches and keys, and reads and sets the clipboard. FFmpeg encodes (VideoToolbox or `libx264`). |
| **Android app** ([android/](android)) | Kotlin with no AndroidX or other libraries. `MediaCodec` decodes straight to a `Surface`, `AudioTrack` plays the sound, and the UI is a "refined noir" design (dark cards, red for the main action, with a light theme) drawn in code. |
| **Protocol** ([Protocol](#protocol)) | A small binary protocol over one TCP connection: video, audio and input share it. UDP broadcast finds PCs on Wi-Fi; `adb reverse` carries the same connection over USB. |
| **Setup** ([host/installer/](host/installer)) | Inno Setup, bundling an embeddable Python, FFmpeg, adb and the Virtual Display Driver, each pinned by version and SHA-256. It also adds the firewall rules. |
| **CI** ([.github/workflows/](.github/workflows)) | GitHub Actions: lint (ruff), unit tests on Python 3.8 and on Windows, an end-to-end install, tray and uninstall test of the setup on a Windows runner, a streaming test on Macs, the Android build, and releases published from a version tag. |

## Install

### 1. On the PC (Windows 10 or 11, 64-bit)

Download **`Splitframe-Setup-<version>.exe`** from the [download page](https://daniilique.github.io) or the [latest release](https://github.com/Daniilique/Splitframe/releases/latest) and run it. That's all; there are no other downloads.

Or install it with winget, in a terminal. The version there can be a little older than the latest release:

```
winget install Daniilique.Splitframe
```
The download links are at the top of the release's notes. The files are also listed under **Assets** at the bottom of the release; click **Assets** if that list is folded.

- **A virtual monitor is added** (the open-source [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver)).
  It appears in *Settings → System → Display*. Drag it to the side of your main screen where the tablet will sit.
  You don't need to set its resolution: Splitframe matches it to the tablet whenever the tablet connects.
- **Splitframe is installed with everything it needs built in:** Python, FFmpeg and adb (for USB).
  Nothing else is installed system-wide, and Python or FFmpeg installs you already have aren't touched.
- **Windows Firewall** lets tablets on your home network connect: only to Splitframe's own Python, and only on its two ports.
- **Splitframe starts when you sign in**, so the tablet can always connect. Untick this during setup to start it from the Start menu instead.
- **No window stays open.** Splitframe runs as an icon next to the clock. Opening it from the Start menu (or clicking the icon) shows its status page in your browser, with the QR code for the tablet.
  Windows may tuck the icon away behind the **^** arrow; drag it next to the clock to keep it in sight.

Because the setup isn't code-signed, Windows SmartScreen may say *"Windows protected your PC"*. Click **More info → Run anyway**.
To upgrade or remove it, see [Upgrade](#upgrade) and [Uninstall](#uninstall) below.

<details>
<summary><b>Checking that a download is genuine</b> (optional)</summary>

Each release file comes with a signed record (a [build provenance attestation](https://docs.github.com/en/actions/security-for-github-actions/using-artifact-attestations/using-artifact-attestations-to-establish-provenance-for-builds)) that it was built by this repository's release workflow, from the tagged source.
With the [GitHub CLI](https://cli.github.com/) installed:

```
gh attestation verify Splitframe-Setup-0.6.0.exe -R Daniilique/Splitframe
gh attestation verify Splitframe-0.6.0.apk -R Daniilique/Splitframe
```

It prints the commit and workflow the file came from, or fails if the file was changed. This works from 0.6.0 on.
Each release also lists every file's SHA-256 in `SHA256SUMS.txt`; in PowerShell, `Get-FileHash Splitframe-Setup-0.6.0.exe` shows a file's hash.

Every app release is signed with the same key. Its certificate's SHA-256 is:

```
41dcd8f5a99780037eb28516188098bf91a5193e5c0e42c6ca9d3c1482fd0b4d
```

To check an APK against it: `apksigner verify --print-certs Splitframe-0.6.0.apk` (from Android's build tools). Android itself refuses to update the app with one signed by any other key.

</details>

### 2. On the tablet

The PC shows the tablet where to get the app, so there is nothing to find on GitHub yourself. Start Splitframe on the PC first. Then pick one way:

- **QR code.** Splitframe's status page on the PC shows a QR code. It opens when the setup finishes, and whenever you open Splitframe from the Start menu.
  Scan the code with the tablet's camera. It downloads the app from Splitframe's release on GitHub, over an encrypted connection, so nothing on your network can swap it. Then:
  1. Open the downloaded file.
  2. Android asks once to let your browser install apps. Allow it, then tap **Install**.
- **Wi-Fi without internet.** The status page also shows an address like `http://192.168.1.20:8790`. Type it into the tablet's browser and tap **Download the app**: the tablet gets the app straight from the PC. That download isn't encrypted, so use it only on a network you trust.
- **USB.** Turn on *USB debugging* on the tablet:
  1. Tap *Settings → About tablet → Build number* seven times.
  2. Turn on *Settings → Developer options → USB debugging*.
  3. Plug the tablet into the PC and tap **Allow** on the tablet.

  The PC installs the app, opens it and connects. You don't need to tap anything else.

Each release also has the app on its own (`Splitframe-<version>.apk`) if you'd rather install it yourself.

### Upgrade

Upgrade the PC first: the tablet gets its update from the PC.

**1. PC.** Download the newer **`Splitframe-Setup-<version>.exe`** from the [latest release](https://github.com/Daniilique/Splitframe/releases/latest) and run it. It installs over the old version:
- It closes a running Splitframe first, so you don't need to quit it yourself.
- It keeps the virtual monitor and its resolutions, the firewall rules and the start-at-sign-in shortcut.
- At the end, leave **Start Splitframe now** ticked.

If you used the old `install.cmd` from v0.1.x, the setup removes that old copy and its shortcuts too.

**2. Tablet**, whichever way it connects:
- **Wi-Fi:** open Splitframe. When the PC has a newer app, an **Update available** button appears at the top.
  1. Tap it. The first time, Android asks you to let Splitframe install apps: turn on *Allow from this source* and go back.
  2. Splitframe downloads the update and checks that it's signed with the same key as itself. Android then asks you to confirm: tap **Update**.
- **USB:** just plug in. The PC sees the older app, updates it, opens it and connects. You don't need to tap anything.
- **By hand:** install the newer `Splitframe-<version>.apk` from the [latest release](https://github.com/Daniilique/Splitframe/releases/latest) over the old one.

In every case your app settings are kept: frame rate, quality, orientation, sound and the stats overlay.
That works because every release is signed with the same key, so Android accepts the new version over the old one.

**Once, from UltraDisplay (0.5.0 or older).** Splitframe was called UltraDisplay until 0.5.0. To Android and Windows it's a different program, so:
- **PC:** the Splitframe setup removes UltraDisplay first, and keeps your options. Its virtual monitor is set up again.
- **USB:** the PC installs Splitframe on the tablet and removes the UltraDisplay app.
- **Wi-Fi:** UltraDisplay on the tablet still finds the PC and offers the update; it installs as **Splitframe**, next to it. Then uninstall **UltraDisplay** from the tablet (*Settings → Apps → UltraDisplay → Uninstall*).
- The app's settings start from the defaults in Splitframe.
An update is offered only when the PC's app has a higher version code than the tablet's, so a tablet already on the PC's version sees no button.

### Uninstall

**PC.** Open *Settings → Apps → Installed apps*, find **Splitframe**, and choose **Uninstall**. Approve the admin prompt.
Splitframe is closed first if it's running. Uninstalling removes:
- Splitframe and everything bundled with it (Python, FFmpeg, adb), from `C:\Program Files\Splitframe`;
- its Start-menu, desktop and sign-in shortcuts;
- its log and options in `%LOCALAPPDATA%\Splitframe`, for the Windows user who uninstalls it;
- its Windows Firewall rules;
- the virtual monitor (the Virtual Display Driver) and the setup's trust in the driver's publisher. If you had the driver before installing Splitframe, it stays.

The driver's settings folder, `C:\VirtualDisplayDriver`, stays, so the resolutions are still there if you reinstall. To remove it too, delete that folder after uninstalling.

If you used the old `install.cmd` from v0.1.x and never ran the setup:
1. Run `install.cmd -Uninstall` from that copy. It removes the host, its shortcuts and its firewall rules.
2. Remove the tools it installed with winget, if nothing else needs them: `winget uninstall Python.Python.3.13`, `winget uninstall Gyan.FFmpeg` and `winget uninstall Google.PlatformTools`.
3. Remove the Virtual Display Driver with its own *Virtual Driver Control* app, or in Device Manager: under *Display adapters*, right-click **Virtual Display Driver** → **Uninstall device** and tick *Delete the driver*.

**Tablet.** Long-press **Splitframe** → **Uninstall** (or *Settings → Apps → Splitframe → Uninstall*). Its settings go with it. If you turned them on for Splitframe and don't need them anymore:
- turn off *Settings → Developer options → USB debugging*;
- take back your browser's permission under *Settings → Apps → (your browser) → Install unknown apps*. (Splitframe's own permission goes with it.)

## Linux (experimental)

A Linux PC can be the PC too. **It has only been tested on one laptop, with Kubuntu 26.04 (KDE Plasma 6.6 on Wayland) and Intel graphics.**

Your desktop must be able to add a virtual monitor through its screen sharing (the ScreenCast portal). If it can't, Splitframe says so when it starts.

### Ubuntu and Kubuntu

1. Download the `.deb` file from the [latest release](https://github.com/Daniilique/Splitframe/releases/latest). (It's there from version 0.16.0 on.)
2. Open it with your software center and click **Install**. Or install it in a terminal, from the folder it's in:

   ```
   sudo apt install ./Splitframe-*.deb
   ```
3. **Open Splitframe** from the application menu. Its status page opens in your browser and shows how to get the app on the tablet, by QR code or USB cable.

The first time a tablet connects, the desktop asks whether Splitframe may share a screen and control the PC. Allow it. Splitframe starts by itself when you sign in.

- **Intel graphics:** also install `intel-media-va-driver-non-free`. The free driver it replaces can't control the video's bitrate on some chips.
- **Firewall:** if you turned on Ubuntu's firewall, let tablets in with `sudo ufw allow Splitframe`.
- **To update,** install the newer `.deb` file the same way, then quit Splitframe from its icon and open it again.
- **To remove it,** use your software center or `sudo apt remove splitframe`. Your options and paired tablets stay in `~/.local/share/splitframe`; delete that folder too if you don't want them.
- **If you ran it from source before,** run `sh Splitframe/host/installer/install-linux.sh --uninstall` in that copy, or your menu keeps opening the old one. Paired tablets stay paired.

### Other Linux systems, or from source

**1. Install what it needs.** On Ubuntu and Kubuntu:

```
sudo apt install git ffmpeg python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-extra gstreamer1.0-pipewire pulseaudio-utils libnotify-bin
```

On Intel graphics, also install `intel-media-va-driver-non-free`. The free driver it replaces can't control the video's bitrate on some chips.

**2. Get Splitframe and add it to the application menu:**

```
git clone https://github.com/Daniilique/Splitframe.git
sh Splitframe/host/installer/install-linux.sh
```

This also starts Splitframe when you sign in; add `--no-autostart` if you don't want that. Keep the folder: Splitframe runs from it.

**3. Open Splitframe** from the application menu. Its status page opens in your browser. Install the app on the tablet from the [latest release](https://github.com/Daniilique/Splitframe/releases/latest), then connect over Wi-Fi.
The first time, the desktop asks whether Splitframe may share a screen and control the PC. Allow it. If you use a firewall, let in TCP port 8790 and UDP port 8791 from your home network.

**To update,** run `git pull` in the Splitframe folder, then quit Splitframe and open it again. **To remove it,** quit it, run `sh Splitframe/host/installer/install-linux.sh --uninstall`, and delete the Splitframe folder and `~/.local/share/splitframe`.

### What's different from Windows

- The virtual monitor is there only while a tablet is connected. Splitframe can't mirror your main screen.
- The icon next to the clock needs a panel that shows such icons, as KDE Plasma's does. Without one, open Splitframe from the application menu again for its status page, which also has the button to stop it.
- A stylus works as a drawing pen with pressure, tilt, side button and eraser, in programs that support drawing tablets, such as Krita. It needs KDE Plasma; elsewhere it works as a mouse. In the app, leave **Pen** on **Drawing pen** (called **Windows Ink** before 0.17). From source it needs one more step, [below](#pen-pressure).
- Matching the tablet's resolution and the shared clipboard need KDE Plasma.
- The on-screen keyboard types letters that aren't in the PC's keyboard layout (Cyrillic on a US layout, for example) in Wayland programs, but not in older X11 ones.
- Of the [host options](#host-options), those about picking a monitor, the Virtual Display Driver and `--zero-copy` do nothing. `--encoder auto` tries `h264_vaapi` (Intel and AMD graphics), then `libx264` (the processor).
- The options file, the log and the paired tablets are in `~/.local/share/splitframe`.

### Pen pressure

The `.deb` package sets this up. When you run Splitframe from source, allow it once, in the folder that has the Splitframe folder:

```
sudo cp Splitframe/host/installer/70-splitframe.rules /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger --sysname-match=uinput
```

This lets the person signed in at the PC make virtual input devices, which Splitframe's pen is. **It applies to all your programs, not only Splitframe:** any of them could then also imitate a mouse or keyboard. To take it back, delete `/etc/udev/rules.d/70-splitframe.rules` and restart the PC; with the package, remove Splitframe and restart. The pen then works as a mouse.

## Mac (experimental)

A Mac can be the PC too, with a virtual monitor, touch, pen, keyboard, sound and shared clipboard. **It has been tested automatically on GitHub's Macs (macOS 15 and 26), and tried on only one real Mac with a tablet and a pen,** so please report what doesn't work. It needs macOS 13 or newer.

1. Download the `.dmg` file from the [latest release](https://github.com/Daniilique/Splitframe/releases/latest). (It's there from version 0.16.0 on.) It works on Macs with Apple chips and with Intel.
2. Open it, and drag **Splitframe** into **Applications**.
3. Open Splitframe from Applications. **The first time, macOS refuses,** because the app isn't registered with Apple (that costs a yearly fee). Go to *System Settings → Privacy & Security*, scroll down to the message about Splitframe, click **Open Anyway**, and confirm.
4. macOS asks for some permissions. Allow them for Splitframe:
   - **Screen Recording**, for the picture and the sound;
   - **Accessibility**, for touch, pen and keyboard;
   - **Local network**, so that the tablet finds the Mac over Wi-Fi.

   Then quit Splitframe from its icon in the menu bar and open it again.
5. The status page shows how to get the app on the tablet, by QR code or USB cable. The icon in the menu bar opens it again, and has the options, the log, *Start at Sign-in* and *Quit Splitframe*.

- **To update,** quit Splitframe and drag the new one into Applications. macOS may then ask for the permissions again. If it doesn't ask and the picture or touch doesn't work, remove Splitframe from the two lists in *Privacy & Security* and open it again.
- **To remove it,** turn off *Start at Sign-in*, quit it, and drag it from Applications to the Trash. Your options and paired tablets stay in `~/Library/Application Support/Splitframe`; delete that folder too if you don't want them.
- **From source:** see [host/mac/README.md](host/mac/README.md).

**What's different from Windows:**
- The virtual monitor is there only while a tablet is connected. Splitframe can't mirror your main screen.
- It adds the monitor in a way that Apple doesn't document, so a macOS update could break it.
- The Windows key is Command: copy is Win+C, not Ctrl+C.
- A stylus works as a drawing pen with pressure, tilt, side button and eraser, in programs that support drawing tablets, such as Krita. In the app, leave **Pen** on **Drawing pen** (called **Windows Ink** before 0.17). macOS passes on 256 levels of pressure.
- Of the [host options](#host-options), those about picking a monitor, the Virtual Display Driver and `--zero-copy` do nothing. `--encoder auto` tries `h264_videotoolbox` (the Mac's graphics chip), then the processor.
- The options file, the log and the paired tablets are in `~/Library/Application Support/Splitframe`.

## Use it

1. Make sure Splitframe is running on the PC: its icon is next to the clock. Open it from the Start menu if you turned off starting at sign-in.
2. Open the app on the tablet:
   - **Wi-Fi:** tap your PC; the app lists PCs on the same network by itself.
   - **USB:** tap **USB cable**.
3. To disconnect, tap **✕ Disconnect** in the top corner, or press Back. The button shows while connecting and for a few seconds once the picture appears. After that, swipe in from the top edge to bring it back.

The PC streams the virtual monitor. Without one, it mirrors your main screen.

The virtual monitor is there only while a tablet is connected. About 5 seconds after the tablet disconnects, it goes away and its windows move to your other monitors. When a tablet connects again, it comes back in the same place. To keep it on all the time on Windows, use the option `--keep-monitor` (see [Host options](#host-options)). It also stays on if it's your main or only monitor, or if you chose the monitor with `--output`.
If your PC isn't listed, tap **Scan again**, or tap *Enter an address* and type the address Splitframe shows.

![The app's connect screen in two columns: on the left the PCs found on Wi-Fi, each card with a Connect button, and Scan again, and under them the list of touch gestures; on the right rows for a USB cable and for entering an address, and the stream settings with a Change link](docs/images/app-connect.png)

**On the PC**, Splitframe's icon next to the clock has everything:
- **Click it** to open the status page: the QR code and address for getting the app, the connected tablet, USB tablets, warnings, and what's happening.
- **Right-click it** for its menu: *Show QR code and status*, *Options...*, *Open log* and *Quit Splitframe*.
- It shows a Windows notification when a tablet connects, and when something needs you, such as tapping **Allow** on a USB tablet.

![Splitframe's icon next to the clock, its tooltip saying "Splitframe: connected to Galaxy Tab S9"](docs/images/tray-icon.png)

![The icon's menu: Show QR code and status, Options..., Open log, Quit Splitframe](docs/images/tray-menu.png) &nbsp; ![A Windows notification from Splitframe: "Tablet connected. Galaxy Tab S9 is now a second screen."](docs/images/notification.png)

The status page, here with a tablet connected over Wi-Fi. It follows Windows' dark or light mode (*Settings → Personalization → Colors*):

![Splitframe's status page in dark mode: a Connected title, a card with the QR code and the address for getting the app, cards for the connected tablet (with a green dot), USB and this PC, then how to connect, paired tablets and recent activity](docs/images/status-page.png)

![The same status page in light mode: an off-white background with white cards](docs/images/status-page-light.png)

*Screenshots from Windows, with example names and addresses.*

**Changing Splitframe's options** (see *Host options* below): right-click the icon, choose **Options...**, and add them to the file that opens, for example `--bitrate 30M`, one or more per line.
Save it, then quit Splitframe and start it again from the Start menu. The file is `%LOCALAPPDATA%\Splitframe\options.txt`.

### Settings

![The app's settings in the dark theme, in two columns: on the left orientation and frame rate as choice bars with the selected one in red, then video quality and theme; on the right pen, switches for sound, shared clipboard and stats, and the paired PCs](docs/images/app-settings.png)

*Screenshots from an Android tablet emulator, with an example PC name.*

Tap the **settings** button (top right) on the app's connect screen. The tablet sends these settings to the PC each time it connects, so changes apply from the next connection.

| Setting | Choices | Notes |
|---|---|---|
| Orientation | Landscape, Portrait, Auto-rotate | See *Portrait* below. |
| Frame rate | Auto, 30, 60, 90, 120 fps | *Auto* adjusts to the tablet (see below). Going above the tablet's refresh rate doesn't help. The settings screen shows that rate. |
| Video quality | Auto, 5–80 Mbit/s | *Auto* adjusts to the network (see below). A number is used as it is: 20–50 Mbit/s for USB or 5 GHz Wi-Fi, 5–10 Mbit/s for busy or 2.4 GHz Wi-Fi. |
| Pen | Drawing pen, Mouse | See [Stylus](#stylus). |
| Theme | Dark, Light | For the connect and settings screens. Dark is the default; the stream is always black. |
| Sound | On/off | Plays the PC's sound on the tablet. |
| Clipboard | On/off | Shares copied text with the PC, both ways, while connected. On by default. See *Shared clipboard* below. |
| Stats overlay | On/off | Shows live stats in the top-left corner. Takes effect when you return to the display. |

*Auto* uses the host's `--fps` and `--bitrate`, which default to 60 fps and 20 Mbit/s.
With video quality on *Auto*, `--bitrate` is the most the PC uses:
- When frames start arriving late, it lowers the bitrate to what the network carried (down to 1.5 Mbit/s).
- After 10 seconds without trouble it tries a quarter more. If that's too much, it goes straight back and waits twice as long before trying again, up to 2 minutes.
- Each change starts a second encoder next to the first. The tablet switches to it at a keyframe, so the picture doesn't pause.
- The PC's log and status page show each change.

With frame rate on *Auto*, `--fps` is the most the PC sends:
- Never more than the tablet's screen shows: a 60 Hz tablet gets 60 fps, even with `--fps 120`.
- When the tablet's decoder can't keep up (frames wait for it, at a large resolution on a slow tablet), the PC lowers the frame rate to what it decodes, down to 15 fps. Frames it can't decode would only add delay.
- The tablet remembers that rate for its resolution for a week, so the next connection starts there.

When you pick a frame rate, the virtual monitor's refresh rate is set to match it, or to the closest rate above it.

**The light theme**, a "paper" version of the same look:

![The connect screen in the light theme, in two columns: an off-white background with white cards, black text and a red Connect button](docs/images/app-connect-light.png)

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
- **Android 16 and later.** On tablets (screens 600 dp and wider), Android doesn't let apps fix their orientation. There the stream always follows how you hold the tablet, as with *Auto-rotate*, whatever the setting. The settings screen says so on such tablets.
- **Arranging the monitor.** The first time you use portrait, open *Settings → System → Display* in Windows and drag the now-tall monitor to where it sits on your desk.

### Shared clipboard

While the tablet is connected, copied text goes both ways:
- **Copy on the PC**, and paste on the tablet. Android shows a small preview of what it got.
- **Copy on the tablet**, in any app, then switch back to Splitframe: it sends the text when it reconnects. Android only lets the app on screen read the clipboard, so it says *Splitframe pasted from your clipboard*.
- Something copied on the PC while the tablet wasn't connected arrives when it connects.

Only text is shared, up to 1 MB. Text that an app marks as private stays where it was copied: on Windows, password managers mark their copies that way, and on Android, apps mark passwords as sensitive (built into Android 13 and later; many password managers do it on older versions too).
Both sides need Splitframe 0.10 or later. Turn it off in the app's settings, or start the PC with `--no-clipboard`.

### Stats overlay

Turn on *Show stats* in Settings to see:

```
60 fps   18.4 Mbit/s   2560×1600
latency 21 ms  (network 9 · decode 12)   max 34
ping 3 ms
```

- **fps** counts frames actually shown on the tablet. **Mbit/s** is the video data received. Both are measured over the last second.
- **latency** runs from the moment the PC finishes encoding a frame to the moment the tablet displays it. **max** is the worst frame in the last second.
  - **network** covers any waiting on the PC plus the transfer to the tablet.
  - **decode** is the tablet's hardware decoder, from the frame's arrival to it being shown.
  - Screen capture and encoding on the PC, usually a few ms, happen before the PC's timestamp, so they aren't included.
- **ping** is the round trip over the connection.
- **caught up: skipped** appears when frames were dropped in the last second to stay live: the tablet got several at once and showed only the newest, or it was over a second behind and dropped frames up to the next keyframe.
- **auto quality** is the bitrate the PC picked, when video quality is *Auto*.
- **auto N fps** is the frame rate the PC lowered to because the tablet's decoder couldn't keep up, when frame rate is *Auto*.

![The stream screen: the PC's picture fills the tablet, with the stats overlay in the top-left corner showing the frame rate, 17.7 Mbit/s, 2560×1600, latency 24 ms and automatic quality](docs/images/app-stream.png)

*The stream screen with the stats overlay on. The picture is the PC's full screen; here it's Splitframe's built-in test image (`--test-pattern`), streamed to a 1280×800 tablet emulator over a USB-style connection.*

**How it's measured.** The PC and tablet clocks aren't synchronized, so the app pings the host once a second.
It estimates the offset between the two clocks from the replies, NTP-style, and trusts the reply with the shortest round trip.
For about the first second the overlay shows "syncing clocks…".

**Using it to diagnose problems:**
- High **network** latency, or a **ping** that jumps around, points to Wi-Fi as the bottleneck. Set video quality to *Auto*, or use USB.
  When the connection can't carry the bitrate at all, the PC skips to the next keyframe instead of falling behind: the picture pauses for a moment, then is live again. With a fixed video quality, or when *Auto* is already at its lowest, the app then shows a tip and the PC's log says *The network is too slow*.
- **fps** below your setting while network latency stays low usually means the PC can't capture or encode that fast.
  Try a lower frame rate, or run the host with `-v` to see which encoder it uses.

### Automatic resolution

When the tablet connects, the host switches the virtual monitor to the tablet's native resolution, for example 2560×1600.
- If the driver doesn't offer that mode yet, the host adds it to `C:\VirtualDisplayDriver\vdd_settings.xml`.
  The first time, it backs up the original as `vdd_settings.xml.splitframe.bak`.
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

The app's main screen lists these too.

| Gesture on the tablet | What the PC sees |
|---|---|
| Tap | Left click (tap twice for a double-click) |
| Drag with one finger | Left-button drag (select text, move windows) |
| Long press | Right click |
| Drag with two fingers | Scroll, vertical and horizontal |
| Tap with two fingers | Right click |
| Hold two fingers | Opens or closes the on-screen keyboard |
| Pinch with two fingers | Zooms the picture in or out, up to 5 times. Keep both fingers down and slide them to move the picture. Only on the tablet: the PC's monitor stays as it is |

### Keyboard

**Hardware keyboards** (Bluetooth or USB on the tablet) work like a keyboard plugged into the PC.
- Every key goes through, including Ctrl/Alt/Win shortcuts, F-keys, arrows and keys you hold down.
- Set the tablet's physical-keyboard layout to *English (US)* (Android Settings → System → Keyboard → Physical keyboard).
  Choose your real layout in Windows instead, so the layout isn't applied twice.
- Android keeps a few system shortcuts for itself and doesn't pass them to apps. Which ones depends on the tablet, for example Alt+Tab or Meta+Tab.

**The on-screen keyboard** opens when you **hold two fingers** on the screen for half a second. Or swipe in from the top edge and tap **Keyboard**.
- Text is typed as Unicode, so accents, other alphabets and emoji arrive exactly as typed, whatever the PC's layout.
- Some games and remote-desktop apps ignore Unicode typing. Use a hardware keyboard for those.
- A key bar at the top of the screen adds **Esc, Tab, Ctrl, Alt, Win, Shift, arrows and Del**.
  Ctrl, Alt, Win and Shift are sticky: tap Ctrl, then type `c`, to send Ctrl+C.
- **✕** closes the keyboard and the key bar. **Disconnect** ends the connection.

![The on-screen keyboard over the stream, with Splitframe's key bar at the top: Esc, Tab, Ctrl, Alt, Win, Shift, the arrows, Del, ✕ and Disconnect](docs/images/app-keyboard.png)

*The key bar over the tablet's own keyboard (here Gboard). The picture behind is Splitframe's test image, on a tablet emulator.*

**Stuck keys.** Keys can't stay stuck on the PC. Any key still held is released when the tablet disconnects or the app loses focus.

### Stylus

This section is about Windows; for the others, see [Linux](#linux-experimental) and [Mac](#mac-experimental).

A stylus (S Pen, USI pen and similar) is passed to Windows as a real **Windows Ink pen** (Windows 10 1809 or later):

- **Pressure** has 1024 levels and works in Krita, Photoshop, Clip Studio, OneNote, Whiteboard, Xournal++ and other apps.
- **Tilt** is sent when the tablet reports it.
- **Hover** moves the cursor before the pen touches, on tablets that report hover.
- **Barrel button + touch** acts as a right click.
- **Eraser end** is sent as the eraser, on pens that have one.

**Palm rejection.** Finger touches are ignored while the pen is near the screen and for half a second after it leaves.

**Pen as a mouse.** Some apps, Photoshop in some setups, ignore the pen because Splitframe simulates it in software instead of installing a tablet driver. In the app's **Settings → pen**, choose **mouse**: the pen then drives the mouse and works in every app, without pressure or tilt. On Windows older than 10 1809 the pen always works this way.

![The app's pen choice: a dialog with a short explanation, then "Drawing pen" (selected, with a check mark) or "Mouse"](docs/images/app-pen-setting.png)

In Photoshop, pressure also needs Windows Ink turned on: create a text file `PSUserConfig.txt` with the line `UseSystemStylus 1` in Photoshop's settings folder (`%APPDATA%\Adobe\Adobe Photoshop <version>\Adobe Photoshop <version> Settings`), and restart Photoshop.

In Krita, pressure needs **Settings → Configure Krita → Tablet settings → Windows 8+ Pointer Input (Windows Ink)**, and a restart of Krita. Without it the pen draws lines of one thickness.

Windows blocks input into apps running as administrator (Task Manager, installers) unless the host also runs as administrator.
`--no-input` makes the tablet display only.

### With the laptop's lid closed

You can close the laptop and keep working on the tablet or phone, which also saves the laptop's battery. It's off at first. To turn it on, right-click Splitframe's icon next to the clock and tick **Keep working with the lid closed**, or tick it on the status page.

- It counts only while a tablet or phone is connected. A minute after it disconnects, closing the lid works as before. If the lid is closed then, the laptop goes to sleep.
- **Don't carry the laptop in a bag while it's connected:** it stays on, and can get hot.
- It works on Windows and on Linux (KDE Plasma 6, GNOME). A Mac with its lid closed needs a real monitor, so there's no such choice there.
- If your company manages the PC, it may not allow the change. The log then says so.

With the lid open or closed, the computer doesn't fall asleep by itself while a tablet or phone is connected.

### Disconnecting

Tap **✕ Disconnect** in the top corner, or press Back. So it doesn't cover the PC's screen, the button shows only while connecting, for a few seconds once the picture appears, and when you swipe in from the top edge. It's also on the keyboard's key bar.
The app reconnects on its own if the host restarts.

![The stream with the Keyboard and Disconnect buttons in the top-right corner and the first-time tip at the bottom: "Tip: for the keyboard, hold two fingers on the screen. Swipe in from the top edge for the Keyboard and Disconnect buttons."](docs/images/app-disconnect.png)

### Host options

| Option | Default | Notes |
|---|---|---|
| `--output N` | auto | Index of the monitor to capture and control (see `--list-outputs`). By default: the virtual display, else the main monitor (mirrored). |
| `--list-outputs` | | Prints the monitors on the main GPU and exits. |
| `--no-audio` | | Doesn't send the PC's sound. |
| `--no-input` | | Ignores touch, pen and keyboard input from the tablet. |
| `--no-clipboard` | | Doesn't share copied text with the tablet, either way. |
| `--no-auto-resolution` | | Keeps the virtual monitor's resolution as it is. |
| `--portrait` | `auto` | Portrait method: `auto` (native, else rotate), `native` or `rotate`. |
| `--keep-monitor` | | Windows: leaves the virtual monitor on while no tablet is connected. |
| `--lid-closed` | | Windows and Linux laptops: keeps working with the lid closed while a tablet is connected, like the choice on the status page. |
| `--resize-any-monitor` | | Turns off the virtual-display safety check, for other virtual monitor drivers. |
| `--vdd-settings PATH` | `C:\VirtualDisplayDriver\vdd_settings.xml` | Virtual Display Driver settings file. |
| `--fps` | `60` | The default when the app's frame rate is set to *Auto*. |
| `--bitrate` | `20M` | The default when the app's video quality is set to *Auto*. |
| `--encoder` | `auto` | Tries `h264_nvenc`, then `h264_qsv`, `h264_amf`, `h264_mf` and `libx264`, in that order. |
| `--zero-copy` | off | Passes GPU frames straight to NVENC, AMF or QSV with no CPU copy. Experimental. |
| `--no-mouse` | | Hides the cursor in the stream. |
| `--test-pattern` | | Streams a test image. Works on macOS too, for testing the app without Windows. |
| `--no-discovery` | | Don't answer the app's Wi-Fi search. |
| `--apk PATH` | `Splitframe.apk` next to the host | The app to hand out to tablets, at `http://<PC>:8790/` and over USB. |
| `--no-usb-install` | | Don't install or update the app on USB-connected tablets. |
| `--no-adb` | | Don't use USB at all. |
| `--ffmpeg PATH`, `--adb PATH` | bundled, else PATH | Use another FFmpeg or adb. |
| `--discovery-port` | `--port` + 1 (`8791`) | UDP port for the Wi-Fi search. |
| `--tray` | | Runs without a console: the icon next to the clock, the status page and a log file. Also reads the options file. The Start menu shortcut uses it. Works on [Linux](#linux-experimental) too, but not on a Mac. |
| `--show` | | With `--tray`: opens the status page. If Splitframe is already running, that copy opens it instead. |
| `-v` | | Prints the ffmpeg command line and fps stats. |

## FAQ

**Which devices does it work with?**
The PC needs 64-bit Windows 10 (version 1809 or newer) or Windows 11. The tablet needs Android 8.0 or newer; Android phones work too.
A Linux PC can be the PC too, but that's experimental and only tested on KDE Plasma: see [Linux](#linux-experimental). So can a Mac, also as an experiment: see [Mac](#mac-experimental).

**Does it need the internet?**
No. Everything stays on your home network or the USB cable. The setup has everything built in and downloads nothing while installing.
The QR code downloads the app from GitHub, so it needs the tablet to be online once. Without internet, use the PC's address or USB instead.

**Is it safe to use?**
Yes. The connection is encrypted (TLS), and the PC streams only to tablets it has paired with. A new tablet pairs the first time it connects: over USB by itself, since the cable shows it's yours; over Wi-Fi the PC asks you first, and both screens show a 6-digit code. Allow it only if the codes match: if they don't, something on the network is in the middle.
The firewall rules still only allow *private* networks, and the app download from the PC's address isn't encrypted (see [Known limitations](#known-limitations)). On a public network (a café, a hotel), use USB.

**How do I remove a tablet?**
On the PC, open the status page (the icon next to the clock) and click *Forget* next to the tablet, or *Forget all*. It has to pair again to connect. On the tablet, *Settings > Paired PCs > Forget all* does the same the other way round.

**USB or Wi-Fi: which is better?**
USB is steadier and usually has less lag, and it charges the tablet, but it needs USB debugging turned on. Wi-Fi needs no setup on the tablet; use 5 GHz Wi-Fi for the best results.
You can switch any time: both work with the same PC.

**Can I mirror my main screen instead of extending it?**
Yes. Without the virtual monitor, Splitframe mirrors the main screen. With it, add `--output N` with your main monitor's number (see *Changing Splitframe's options* and `--list-outputs`).

**Can I use more than one tablet?**
Not at the same time: a new connection replaces the current one.

**What resolution and frame rate does it use?**
The virtual monitor is set to the tablet's own resolution, in landscape or portrait. The frame rate is 60 fps, or less if the tablet's screen or decoder is slower, unless you pick 30, 90 or 120 in the app's Settings, and video quality ranges from 5 to 80 Mbit/s.
Turn on the stats overlay in Settings to see the actual frame rate and delay.

**Does the stylus work in drawing apps?**
Yes, in apps that support a drawing pen (on Windows that's Windows Ink: most drawing and note apps): pressure, tilt, the barrel button and the eraser end all work. If an app ignores the pen, set **Settings → pen** to **mouse** in the app; see [Stylus](#stylus). Without a stylus, touch works as the mouse.

**Does the PC still play sound itself?**
Yes. With *Play the PC's sound* on, the sound plays on the tablet as well as on the PC. Mute the PC's speakers if you only want it on the tablet.

**Does the tablet's screen stay on?**
Yes, while it's showing the PC. It turns off as usual on the app's other screens.

**Where is Splitframe on the PC?**
It runs as an icon next to the clock, with no window. Click the icon, or open Splitframe from the Start menu, to see its status page with the QR code. To stop it, right-click the icon and choose **Quit Splitframe**; it starts again at sign-in, or from the Start menu.
If you can't see the icon, click the **^** arrow next to the clock.

**Can I see what it's doing, like before, in a console?**
Yes: quit it from the icon, then run `"C:\Program Files\Splitframe\Splitframe.cmd"` in a Command Prompt. It prints everything there, and takes options on the command line.

**Why is the setup so large (about 44 MB)?**
It includes everything Splitframe needs: Python, FFmpeg (screen capture and video encoding), adb (USB), the virtual monitor driver and the tablet app.

**Where does it install things?**
Splitframe itself goes to `C:\Program Files\Splitframe`. The virtual monitor's settings are in `C:\VirtualDisplayDriver`. Nothing else is installed system-wide.

**Will it change my main monitor's resolution?**
No. Splitframe only changes the resolution of a virtual monitor, never of your main or a real monitor (see *Automatic resolution*).

**Why isn't the app on the Play Store?**
It's a personal project. You get it from your own PC instead, or from this repository's Releases page.

**Is this SuperDisplay?**
No. It's a personal project modeled on SuperDisplay, not affiliated with it, and it doesn't work with the SuperDisplay app.

## Privacy policy

Splitframe doesn't collect, send or sell any personal data. It has no accounts, no ads, no analytics and no crash reporting, and it never contacts the developer or any online service (except that the app from Google Play asks Google Play whether you've bought it).
Everything it does stays between your PC and your tablet, over your own network or a USB cable, encrypted.

The full policy, including what travels between the PC and the tablet and what each side stores, is at [daniilique.github.io/privacy.html](https://daniilique.github.io/privacy.html).

## Running from source (development, or without the setup)

This is for Windows. For Linux, see [Linux](#linux-experimental); for a Mac, see [Mac](#mac-experimental).

You need:
- Python 3.8 or newer. No extra packages are needed.
- FFmpeg 6.0 or newer, with `ddagrab`, for example `winget install Gyan.FFmpeg`.
- adb on PATH, for USB.
- Optionally, the Virtual Display Driver.

```
python host\splitframe_host.py --list-outputs   # each monitor's index, size and position
python host\splitframe_host.py                  # stream (the virtual monitor if there is one)
python host\splitframe_host.py --apk android\app\build\outputs\apk\github\release\app-github-release.apk   # also hand out the app
pythonw host\splitframe_host.py --tray --show       # as the setup runs it: no console, an icon next to the clock
```

Allow Python through the Windows Firewall on private networks when Windows asks.

## Protocol

**Discovery.** The app broadcasts the UDP datagram `SPLITFRAME?` to port 8791.
It sends it to both 255.255.255.255 and the subnet's own broadcast address, because a VPN can capture the first.
Each host replies with `{"service":"splitframe","name":"<PC name>","port":8790,"version":1,"app":102,"app_version":"0.1.2","fp":"<64 hex>"}`.
`app` is the version code of the app the PC hands out (0 if none); the app offers an update when it's newer than itself.
`fp` is the SHA-256 fingerprint of the PC's certificate, so the app can show whether it has paired with that PC.

**App download.** The stream port also answers plain HTTP, told apart from TLS by the first byte, and from the app by the first line:
`GET /` is the download page, `GET /Splitframe-<version>.apk` is the app (any path ending in `.apk` works), and `GET /app.json` is its version.
The app's **Update available** button downloads `/Splitframe.apk` itself and installs it with Android's `PackageInstaller` only if it's signed with the app's own key (GitHub build only: the Play build has no `REQUEST_INSTALL_PACKAGES`).
Over USB, the host compares the installed version (`dumpsys package`) with its own and runs `adb install -r` when it's newer.
After a fresh install, it opens the app with `--ez connect_usb true`, which connects straight away.

**Encryption and pairing.** The app connects with TLS. The PC's certificate is self-signed: a P-256 key the host makes on first run, in pure Python ([host/splitframe_security.py](host/splitframe_security.py)).
The app accepts any certificate in the handshake, then looks up its fingerprint. Everything below runs inside TLS.
- The hello carries `"id"` (the tablet's random ID) and `"commit"` (see below). If the app has paired with this certificate, it also carries `"secret"`. A valid secret gets `{"status":"ok"}`.
- A new tablet connecting over USB (from 127.0.0.1, through `adb reverse`) gets `{"status":"paired","secret":"..."}` at once.
- Over Wi-Fi, the tablet pairs with a 6-digit code (short authentication string):
  - `commit` is `sha256("splitframe-commit-v1" + nonce_t)`. The host answers `{"status":"pairing","nonce":nonce_h}`, and the tablet reveals `{"nonce":nonce_t}`.
  - Both show the first 8 bytes of `sha256("splitframe-pair-v1" + fingerprint + id + nonce_t + nonce_h)`, mod 10^6.
  - A device in the middle would have its own certificate, so the codes would differ. The commitment stops it from trying nonces until they match.
  - When the user allows it on the PC: `{"status":"paired","secret":"..."}`. Otherwise `{"status":"denied"}`.
- Anything else gets `{"status":"error","message":"..."}`, and the host closes the connection. So does an app from before 0.6, which sends a plain JSON hello.
- The `ok` and `paired` answers also list what the host takes (`"lag_reports"`, `"decode_reports"`, `"clipboard"`; see below), and from 0.13.3 its name, `"pc_name"`: the app shows it in its list of paired PCs. `"clipboard"` is `false` when the PC doesn't share the clipboard (`--no-clipboard`).

**Stream:**

Host → client packets use types 1 and 2 for H.264, types 3 and 4 for audio, and types 5 and 6 for stats:
- **3** is the audio format, as JSON: `{"rate":48000,"channels":2,"format":"f32"}`.
- **4** is PCM audio data.
- **5** is a frame timestamp, sent just before each frame: `u64` host milliseconds, when the frame left the encoder.
- **8** is a notice, as JSON. `{"behind":true}` means the network can't keep up, so the host is skipping frames. `{"bitrate":4500000}` is the bitrate automatic quality picked. `{"fps":30}` is the frame rate automatic frame rate picked.
- **6** is a pong: `u32` echoed client time, then `u64` host milliseconds.
- **10** is text copied on the PC, UTF-8, with lines ending in `\n`. Sent only when the hello has `"clipboard": true`.
- The hello message's `"audio": true` asks the host for audio.


1. The client sends one JSON line: `{"width":2560,"height":1600,"dpi":320,"name":"...","audio":true,"fps":60,"bitrate":20000000,"id":"..."}`, plus the pairing fields above.
   For `fps` and `bitrate`, 0 means the host's default is used.
   With `fps` 0, optional `"refresh"` (the screen's fastest refresh rate) and `"max_fps"` (how fast it decoded at this size before) cap it.
   After that, it sends input messages: a type byte, then a payload whose size depends on the type.
   - `1 MOVE u16 x, u16 y`: the position, on a 0–65535 scale across the monitor
   - `2 BUTTON u8 button, u8 down, pad`: button 0 is left, 1 is right, 2 is middle
   - `3 WHEEL i16 vertical, i16 horizontal`: 120 is one notch
   - `4 PEN u16 x, u16 y, u16 pressure, i8 tiltX, i8 tiltY, u8 flags` (10 bytes): the flags mark contact, barrel button, eraser, in range and "drive the mouse instead"
   - `5 KEY u16 virtual-key, u8 down, u8 flags`: flag bit 0 marks an extended key
   - `6 CHAR u16 UTF-16 unit, pad`: typed with `KEYEVENTF_UNICODE`
   - `8 LAG i32 ms`, every half second: the average network latency of the frames shown since the last one. Sent only when the host's `ok`/`paired` answer has `"lag_reports":true`, because hosts before 0.7 stop reading input at a type they don't know.
     Automatic quality compares it with the lowest seen. Over a second more, the host also sends nothing until the next keyframe, so buffers it can't see (the Wi-Fi's, or a tablet decoding slower than frames come) can drain.
   - `9 DECODE u16 fps, pad`: the decoder can't keep up, and this is how many frames a second it decoded while frames waited for it. At most every 3 seconds; lag reports pause meanwhile. Sent only when the answer has `"decode_reports":true`. With `fps` on auto, the host lowers the frame rate below it.
   - `7 PING u32 client milliseconds`: sent once a second, and answered with a type-6 pong
   - `10 CLIPBOARD u32 length`, then that many bytes of UTF-8: text copied on the tablet, at most 1 MiB. Sent only when the hello asked for the clipboard and the answer has `"clipboard":true`.
2. The host then sends packets in a loop: `u8 type | u8 flags | u32 BE length | payload`.
   - type `1` is SPS/PPS, type `2` is one access unit.
   - flags bit 0 marks a keyframe.
   - The payload is Annex-B H.264.

ffmpeg's output is read as FLV, so each frame's boundary is known as soon as the frame is encoded. A raw H.264 stream would add one frame of latency.

The host reads ffmpeg's output as fast as it comes, and a separate thread sends it. A frame that has waited more than 150 ms isn't sent: the host skips to the next keyframe (later frames depend on the skipped ones).
The socket's send buffer is kept to about 1/16 s of video, so frames wait where they can be skipped, not in the operating system.
On the tablet, if the decoder has several frames ready at once, only the newest is shown.

## Building and releasing

**Releases.** Move the *Unreleased* entries in the [Changelog](#changelog) under a heading for the new version, and commit.
Then push an annotated version tag whose message lists the same changes. The **Release** workflow then:
1. builds the app;
2. builds the Windows setup, the Linux package and the Mac app with that app inside;
3. publishes all four, with their checksums and a signed record of where they were built (`gh attestation verify`).

```
git tag -a v0.3.0          # opens an editor: a title line, a blank line, then the change list
git push origin v0.3.0
```

For example, this tag message:

```
Splitframe 0.3.0

- What changed, in one bullet per change. A long bullet can be
  wrapped onto an indented line.
- Another change.
```

The release notes then start with direct download links for the setup and the app, then the change list (the message without its title line, with wrapped bullets joined), followed by GitHub's "Full Changelog" link.
A tag without a message (`git tag v0.3.0`) still releases, but its notes have only the link, and the workflow shows a warning.

- Tags with a suffix, such as `v0.2.0-beta1`, become pre-releases.
- The tag also sets the app's version: `v1.2.3` becomes version 1.2.3, with version code 10203. Use a higher version each time, or Android won't install the new app over the old one (and the PC won't offer it as an update).
- Running the workflow by hand is a dry run: it builds the files and keeps them for 7 days but publishes nothing.

**winget.** After a release, [packaging/winget/manifest.py](packaging/winget/manifest.py) writes its manifests from the release's setup file, in the folder layout of [microsoft/winget-pkgs](https://github.com/microsoft/winget-pkgs):

```
python packaging/winget/manifest.py 0.6.0 Splitframe-Setup-0.6.0.exe --out winget
```

Submit them as a pull request to that repository. The **Windows host** checks run `winget validate` on a CI build's manifests.

**The setup program** is built by [host/installer/build.ps1](host/installer/build.ps1) on Windows, with Inno Setup.
It downloads Python (embeddable), FFmpeg (gyan.dev essentials), adb and the Virtual Display Driver at pinned versions and checks their SHA-256 hashes.
To update one, change its URL and hash together in that script.
[system.ps1](host/installer/system.ps1) is the part that runs as administrator: the driver, its settings folder and the firewall rules.

**The Linux package** is built by [host/installer/build-deb.sh](host/installer/build-deb.sh) on Ubuntu or Debian. It has only Splitframe and the app; the rest comes from the system's own packages.

**The Mac app** is built by [host/installer/build-mac.sh](host/installer/build-mac.sh) on a Mac, for Apple chips and Intel. It has Python, adb and a small FFmpeg built from source inside, each pinned by its SHA-256. It isn't signed with an Apple developer certificate.

**The app.** Every push to `main` that changes the app builds it on GitHub Actions: see the **Android APK** run's `Splitframe-<commit>` artifact. To build it yourself:

```
cd android
./gradlew assembleGithubRelease    # Windows: gradlew.bat assembleGithubRelease
adb install -r app/build/outputs/apk/github/release/app-github-release.apk
```

**Two builds of the app.** Both have the same package name and are signed with the same key, so either installs over the other:
- `github`: GitHub releases and the copy the PC hands out. It offers updates from the PC.
- `play`: for Google Play, whose rules don't allow an app to update itself. It doesn't offer updates; Play does that. It has a 7-day trial and a one-time purchase, and is the only build with a library (Google Play Billing). Build it with `./gradlew bundlePlayRelease`. It's an App Bundle in `app/build/outputs/bundle/playRelease/`.

The release workflow builds both. Only the `github` app is published on the release page. The `play` bundle is kept with the workflow run as the `play-bundle` artifact, for uploading in Play Console.
The PC doesn't install over an app that Google Play installed, even an older one, and leaves updating it to Play.

**Signing.** Released apps are signed with a secret release key that isn't in the repository:
- For Google Play, give Play App Signing this same key ("use an existing key"), so Play's copies and the release page's are signed alike.
- The release workflow gets it from the repository's secrets: `RELEASE_KEYSTORE_BASE64` (the keystore, base64), `RELEASE_KEYSTORE_PASSWORD` and `RELEASE_KEY_ALIAS`. It refuses to publish an APK whose certificate doesn't match [android/release-cert.sha256](android/release-cert.sha256).
- The owner keeps a backup of the keystore outside the repository. Without it, released apps can't be updated without uninstalling them.
- Every other build (the **Android APK** workflow's artifacts, and local builds) is signed with the project's debug key, `android/app/debug.keystore`, committed on purpose. Such a build can't be installed over a released app without uninstalling it first, and the reverse is also true.
- To sign a local release build with the release key, set `UD_RELEASE_KEYSTORE` (the keystore's path), `UD_RELEASE_KEYSTORE_PASSWORD` and `UD_RELEASE_KEY_ALIAS` before running Gradle.

## Development checks

Three GitHub Actions workflows run on every push:
- **Android APK** builds the app.
- **Windows host** checks the host:
  - lints it with `ruff`;
  - runs the unit tests on Python 3.8, the oldest supported version, and on Windows;
  - on a real Windows runner, checks the Windows struct layouts and calls the real DXGI and display APIs;
  - runs a streaming smoke test against the real host, including a browser downloading the app mid-stream;
  - builds the setup program, installs it silently, checks the virtual monitor, firewall rules and shortcuts, streams with the installed copy (its own Python and FFmpeg), runs it in tray mode (the icon's window, the log, a second start handing over to the first, quitting), then uninstalls it and checks that nothing is left;
  - on Ubuntu, builds the Linux package, installs it, draws with its virtual pen, streams with it, runs it in the background, then removes it and checks that nothing is left.
- **Release** publishes a release when you push a version tag.

To run the host checks locally:

```
python -m unittest discover -s host/tests      # unit tests (standard library only)
python host/tests/smoke_stream.py              # end-to-end: needs ffmpeg
ruff check host                                # lint (pip install ruff)
```

## Troubleshooting

Splitframe's status page explains most problems as they happen: click its icon next to the clock. Its *Activity* list, and the full log (right-click the icon → **Open log**), say what went wrong.
If Splitframe can't start at all, it says why in a message box.

To try an option from the list below once, quit Splitframe from its icon, open a Command Prompt and run, for example:

```
"C:\Program Files\Splitframe\Splitframe.cmd" --list-outputs
```

To keep an option, add it with **Options...** instead (see [Use it](#use-it)).

### Installing on the PC

- **No download links on the release page.** They're at the top of the release's notes, and the files are listed under **Assets** at the bottom of the page (click **Assets** if it's folded). The repository's main page doesn't list them: open [the latest release](https://github.com/Daniilique/Splitframe/releases/latest).
- **"Windows protected your PC".** The setup isn't code-signed. Click **More info → Run anyway**.
- **The virtual monitor isn't in Windows' display settings, or is turned off there.** That's normal while no tablet is connected: Splitframe turns it on when one connects.
- **The virtual monitor is missing after setup.** Setup says so if the driver couldn't be installed; details are in `C:\Program Files\Splitframe\setup.log`.
  Splitframe then mirrors your main screen. Running the setup again retries.
- **The virtual monitor shows the same picture as the main screen.** Windows is duplicating it. In *Settings → System → Display*, choose **Extend these displays**.
- **"Port 8790 is already in use. Is Splitframe already running?"** Another copy is running, most likely in a console (`Splitframe.cmd`): close that window, or quit the copy next to the clock, then start it again.
  After upgrading from the old `install.cmd`, also remove any leftover *Splitframe Host* shortcut from your Startup folder (`shell:startup` in the Run box).

### Getting the app onto the tablet

- **The QR code doesn't download anything.** It needs internet on the tablet. Without it, type the address under the QR code into the tablet's browser instead.
- **The address doesn't open on the tablet.**
  - The tablet must be on the same Wi-Fi network as the PC, and Windows must treat it as *Private* (see *PC not found on Wi-Fi* below).
  - The PC may have several addresses, for example with a VPN or virtual network adapters. The status page lists them all under *This PC*: try the others.
- **The tablet's browser won't install the app.**
  - Allow *Install unknown apps* for the browser when Android asks. If you missed it, find the setting under *Settings → Apps → (your browser)*.
  - If the browser warns about the file, or blocks the download from the PC's address as insecure (the PC serves it over plain HTTP on your home network), choose *Download anyway* or *Keep*.
  - Play Protect may ask to scan the app the first time; that's expected for apps that aren't from the Play Store.
- **USB: nothing happens when the tablet is plugged in.** The status page's *USB* card says "Nothing plugged in", so the PC doesn't see the tablet.
  - Use a data cable (some cables only charge), and check that *USB debugging* is on.
  - If the tablet asks what the USB connection is for, choose *File transfer*.
  - Some brands need their own Windows USB driver for USB debugging, for example *Samsung USB Driver for Mobile Phones*. Install it from the maker's website.
  - To check, run `"C:\Program Files\Splitframe\bin\adb.exe" devices` in a Command Prompt: the tablet should be listed as `device`.
- **USB: Splitframe keeps asking to tap "Allow".** The prompt on the tablet was dismissed. Unplug, then on the tablet choose *Developer options → Revoke USB debugging authorizations*, plug in again and tap **Allow**.
- **USB: the app wasn't installed.** Splitframe's notification and its status page's activity list say why. Common causes:
  - the *Allow USB debugging* prompt wasn't accepted;
  - on Xiaomi devices, *Install via USB* must be turned on in Developer options;
  - an app from a different build is already installed: uninstall it on the tablet, then plug in again.
- **"App not installed" when updating the app by hand.** An app from a different build is already on the tablet. Uninstall it there, then install again; only the app's settings are lost.
- **"The update isn't signed with the same key as this app".** The file Splitframe got from the PC isn't from the same build as the app on the tablet. Either something on the network changed it, or the tablet's app is from a different build, such as a self-built one. Update over USB, or install the app from the [release page](https://github.com/Daniilique/Splitframe/releases/latest). Don't uninstall the app just to make the update fit unless you know where both came from.
- **No "Update available" button.** It appears only over Wi-Fi, and only when the PC's Splitframe has a newer app than the tablet's. Upgrade the PC first, then reopen the app or tap **Scan again**. Over USB, the update happens by itself.

### Connecting and streaming

- **PC not found on Wi-Fi.**
  - The tablet and PC must be on the same network.
  - Windows must treat that network as *Private*. Splitframe warns on its status page, and with a notification, when it's *Public*.
    Fix it in *Settings → Network & internet*: pick the network and choose *Private network*.
  - Guest networks and routers with "AP/client isolation" block discovery and the stream itself. Use USB or a different network.
  - You can always tap *Enter an address* in the app and type the address Splitframe shows.
- **Black screen or the wrong monitor.** Run Splitframe with `--list-outputs` (see the top of this section): it marks the monitor streamed by default. To pick another, add `--output N` with **Options...** (see *Use it*).
- **The pen does nothing in an app, but fingers work** (for example Photoshop). Set the app's **Settings → pen** to **mouse** and reconnect; the pen then works like the mouse, without pressure. To find out more, draw a line and open the log (right-click the icon → **Open log**): `Pen: stroke of … samples, highest pressure …` means the PC got the pen. No `Pen:` lines means the tablet didn't report it as a pen; please [report it](#reporting-a-problem) with the tablet's model.
- **Taps land in the wrong place.** The picture and the touches use the same `--output`, so check that it is the virtual monitor. If you change the monitor layout, reconnect from the tablet.
- **"The driver didn't pick up WxH".** The resolution was added to the settings, but the driver reload didn't apply it.
  Disable and re-enable the virtual display in Device Manager (or reboot) once, then reconnect.
- **No sound.** Check that the PC is actually playing through its *default* output device. Then check that *Play the PC's sound* is ticked in the app.
  If Splitframe keeps logging "Audio: … retrying", the output device may use an unusual format. Formats other than 32-bit float and 16-bit PCM aren't supported yet.
- **Lag over Wi-Fi.** Use 5 GHz Wi-Fi, lower *Video quality* in the app's Settings, or use USB.
- **"No working H.264 encoder".** Only when running from source with your own FFmpeg: that build lacks the encoders. Install the gyan.dev build. The setup's bundled FFmpeg has them.

## Support

Splitframe is a personal project, supported in spare time. There's no paid support and no promised response time, but questions and problem reports are welcome.

**What's supported:**
- the latest release, on both the PC and the tablet. Before asking for help, [upgrade](#upgrade) both: the problem may already be fixed (see the [Changelog](#changelog));
- 64-bit Windows 10 (version 1809 or newer) or Windows 11 on the PC, and Android 8.0 or newer on the tablet or phone;
- Splitframe installed with the setup. Running from source works too, but problems with your own Python or FFmpeg are yours to solve.

**Where to get help:**
1. Read [Troubleshooting](#troubleshooting) and the [FAQ](#faq). Splitframe's status page on the PC also explains most problems as they happen.
2. Search the repository's GitHub issues, including closed ones: someone may have had the same problem.
3. Open a new issue with the details listed in [Reporting a problem](#reporting-a-problem). One problem per issue, please.

For a security problem, don't open an issue: follow the [security policy](#security-policy).

## Contributing

Splitframe is a personal project, maintained in spare time. Issues and pull requests are welcome.
Everyone taking part follows the [code of conduct](#code-of-conduct).

### Reporting a problem

Open an issue on GitHub, unless it's a security problem: report those privately, as the [security policy](#security-policy) says.
Check [Troubleshooting](#troubleshooting) and the [FAQ](#faq) first. Then include:
- the Splitframe version on the PC (Windows **Settings → Apps → Installed apps → Splitframe**) and on the tablet (Android **Settings → Apps → Splitframe**);
- the Windows version, and the tablet's model and Android version;
- USB or Wi-Fi, and whether the problem is with the virtual monitor or a mirrored one;
- what you did, what you expected, and what happened instead;
- Splitframe's log (right-click its icon → **Open log**), from start to the problem. If the setup failed, attach `C:\Program Files\Splitframe\setup.log`.

The log shows your PC's and the tablet's local network addresses. Remove them if you don't want them in the issue.

### Making a change

1. Fork the repository, create a branch from `main`, and open a pull request into `main` when it's ready.
2. Keep within what the project already uses:
   - **The PC host** ([host/splitframe_host.py](host/splitframe_host.py)) is one file that uses only Python's standard library and runs on Python 3.8 or newer. Don't add packages: the setup ships a bare embeddable Python. What only Linux needs is in [host/splitframe_linux.py](host/splitframe_linux.py), which may use PyGObject and GStreamer. What only a Mac needs is in [host/splitframe_mac.py](host/splitframe_mac.py) and, in Swift, [host/mac/](host/mac).
   - **The tablet app** ([android/](android)) is Kotlin with no AndroidX or other libraries, for Android 8.0 and newer.
   - **The setup** ([host/installer/](host/installer)) pins each download's version and SHA-256 hash. Change them together. [system.ps1](host/installer/system.ps1) must run in Windows PowerShell 5.1.
   - A change to how the app and the PC talk to each other must keep working with the other side's previous version, or say clearly that both have to be updated. See [Protocol](#protocol).
3. Add a test for a host change where you can, and run the [development checks](#development-checks). Use the ruff version that CI pins in [.github/workflows/host.yml](.github/workflows/host.yml) (`pip install ruff==0.17.8`), so you see the same lint results.
4. Add a line for each change people will notice under *Unreleased* in the [Changelog](#changelog). Write it for people who use Splitframe, not for developers.
5. Update this README if the change affects installing, using or troubleshooting Splitframe.
6. Write commit messages as a short summary of the change, optionally starting with the area, for example `Setup: …` or `README: …`. Add more detail below a blank line if it helps.

A pull request that changes the app runs the **Android APK** workflow, and one that changes `host/` runs the **Windows host** checks, including a full setup install and uninstall. It can be merged once they pass.

Don't push version tags: the owner makes releases (see [Building and releasing](#building-and-releasing)).
Don't commit passwords, tokens or other secrets. The debug signing key, `android/app/debug.keystore`, is the one exception, and it's committed on purpose; the release key is never committed.
By sending a change, you agree that it's published under the project's [MIT License](LICENSE).

## Code of conduct

This applies to everyone taking part in Splitframe: in issues, pull requests, reviews and commit messages, and in any other place where people talk about the project.

**Do:**
- Be respectful and patient, including with people who are new to the project or to the tools.
- Keep criticism about the code and the ideas, never the person.
- Assume good intent, and ask when something is unclear.
- Accept the owner's decisions about what goes into the project, even when you disagree with them.

**Don't:**
- Harass, insult or threaten anyone, or make demeaning comments about anyone's identity, background or abilities.
- Use sexual language or images.
- Share someone's private information, such as their address, email or network details, without their permission.
- Keep pressing a point after you've been asked to stop.

**Reporting.** If someone breaks these rules, or makes you uncomfortable, open the **⋯** menu on the comment, issue or pull request, choose **Report content**, then **Report to repository admins**; don't reply in public.
Reports are kept confidential. If the problem is with the owner, choose **Report abuse** there instead, which goes to GitHub.

**What happens.** The owner decides what to do, depending on how serious it is:
- a private warning;
- editing, hiding or deleting comments, issues, pull requests or commits;
- blocking the person from the repository, for a while or for good.

## Security policy

### Supported versions

Only the latest release gets security fixes. Fixes come out as a new release; there are no patches for older versions.
To stay covered, [upgrade](#upgrade) the PC, and update the tablet's app when it offers to.

### Reporting a vulnerability

Report it privately with GitHub's **[Report a vulnerability](https://github.com/Daniilique/Splitframe/security/advisories/new)** form (the repository's *Security* tab). **Don't open an issue for it**: issues are public.
Include:
- the Splitframe version, and whether it's on the PC, the tablet or both;
- what an attacker could do, and what they need for it (on the same network, with USB access, signed in to the PC…);
- steps to reproduce it.

This is a personal project, maintained in spare time, so there's no fixed response time. Reports are read, and the reporter is told whether and when a fix is coming.
Please keep the problem private until a release fixes it. Once it's fixed, the [Changelog](#changelog) says so.

A problem in software the setup includes (Python, FFmpeg, adb or the Virtual Display Driver) should go to that project; see [License](#license) for where each comes from.
If the setup should move to a fixed version of one of them, say so in the report.

### Known limitations

Splitframe is built for a trusted home network or a USB cable. These are known and intended, so there's no need to report them:
- **Pairing over Wi-Fi relies on you comparing the code.** If you click *Allow* without checking that the tablet shows the same code, a device in the middle could pair instead. The code changes on every attempt, and a USB pairing needs no code.
- **Anything on the PC that forwards connections counts as USB.** Connections from 127.0.0.1 pair without asking, because that's how `adb reverse` arrives. A port forwarder you set up on the PC yourself (SSH, a VPN client, an Android emulator) would also arrive that way.
- **Discovery isn't authenticated.** On Wi-Fi, another device can answer the app's search for PCs with any name. It can't get a paired tablet's secret, though: that only goes to the certificate it was paired with.
- **Plain HTTP for the app download from the PC.** The PC serves the app without encryption, so on an untrusted network someone could swap it for another.
  - **The QR code avoids it.** With a release's setup, the QR code leads to the same app on GitHub, over HTTPS. The PC checks that its own copy is that exact file first; a self-built setup's QR code leads to the PC instead.
  - **Updates are safe anyway.** Splitframe installs an update only if it's signed with the same key as itself, which only Splitframe's developer has, so a swapped file is turned down. Android checks that too.
  - **A first install from the PC's address has nothing to compare with.** The browser can't check the file. Use it only on a network you trust; otherwise use the QR code or USB.
- **Debug builds use a public key.** Releases are signed with a secret key, but debug builds use `android/app/debug.keystore`, which is in the repository. Anyone can build an app with that key, so install the app only from your own PC's Splitframe or from this repository's releases, never a debug build from someone else.
- **What the setup changes on the PC**, while Splitframe is installed:
  - Windows Firewall allows Splitframe's bundled Python on its two ports (TCP 8790 and UDP 8791), on *private* and *domain* networks.
  - The Virtual Display Driver's publisher (SignPath Foundation) is added to Windows' trusted publishers, so the driver installs without a prompt. Other drivers from that publisher then also install without that prompt.
  - Every user on the PC can change the driver's settings in `C:\VirtualDisplayDriver`, so Splitframe can add resolutions without administrator rights.

  Uninstalling removes all three; the trusted publisher is removed only if the setup added it.
- **USB debugging** lets a PC that you've allowed control the tablet fully. Allow only your own PC, and turn USB debugging off when you don't need it.

## Roadmap

These are plans, not promises: there are no dates, and the order can change. Each item comes from a known gap in this README.
To suggest something, open an issue (see [Support](#support)). When an item ships, it moves to the [Changelog](#changelog).

### Next

- **Test on real hardware.** The automatic checks run on a GitHub test machine with no screen, so these haven't been tried on a real PC and tablet yet: the virtual monitor appearing after the setup installs the driver, the setup's screens, installing the app from the QR code, and the Update button over Wi-Fi.

### Later

- **Linux beyond KDE Plasma.** Test the [Linux host](#linux-experimental) on other desktops and graphics chips.
- **Macs beyond the first version.** Try the [Mac host](#mac-experimental) with real tablets.
- **More sound formats.** Support output devices that use formats other than 32-bit float and 16-bit PCM (see [Troubleshooting](#connecting-and-streaming)).
- **New resolutions without a driver restart.** Apply a new tablet's resolution even when the driver reload doesn't pick it up, without disabling and re-enabling the display in Device Manager.
- **Google Play.** Publish the app there too, so tablets get updates from Play. The app's `play` build, with a 7-day trial and a one-time purchase, is ready for it; the PC program stays on the release page.
- **Zero-copy encoding by default.** Make `--zero-copy` reliable enough to turn on by default, and make it work while rotated to portrait.

### Not planned

- **iPads and other non-Android tablets.** The app is Android-only.

## Changelog

Newest first. Each version's [release page](https://github.com/Daniilique/Splitframe/releases) has the downloads and a link to the full list of commits.
Splitframe was called UltraDisplay up to 0.5.0; the entries below keep that name.
Versions 0.2.2 to 0.2.14 changed only this README and the setup's license files; the tablet app in them differs only in its version number.

### Unreleased

- **Windows: install with winget.** Splitframe is in Microsoft's package list: `winget install Daniilique.Splitframe`.

### [0.18.3](https://github.com/Daniilique/Splitframe/releases/tag/v0.18.3) (2027-01-01)

- **PC: a Forget all button.** The status page can forget all paired tablets at once.

### [0.18.2](https://github.com/Daniilique/Splitframe/releases/tag/v0.18.2) (2027-01-01)

- **App: smoother settings.** The red highlight of **Orientation** and **Frame rate** slides to the option you tap, and you can drag it with your finger. The switches slide too.

### [0.18.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.18.1) (2027-01-01)

- **The app's logo is next to its name** in the app, on the PC's status page and on the page for getting the app, in place of the red square.

### [0.18.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.18.0) (2027-01-01)

- **The app from Google Play has a 7-day free trial, then a one-time purchase.** The 7 days start the first time you connect. The app from this page and from your PC stays free, and so does the program on the computer.
- **The app speaks seven more languages:** Ukrainian, Spanish, Portuguese (Brazil), German, French, Japanese and Russian. It follows the language of your tablet or phone; or choose one in **Settings → Language**. The program on the computer is still in English.
- **App: a new way to open the keyboard.** Hold two fingers on the screen for half a second, or swipe in from the top edge and tap **Keyboard**. The three-finger tap is gone: some phones and tablets use three fingers for their own gestures, such as screenshots.
- **App: pinch to zoom.** Spread two fingers to make the picture larger, which makes small buttons easier to hit on a phone. Slide both fingers during the pinch to move around, and pinch them together to zoom out. Dragging with two fingers still scrolls.
- **Keep working with the laptop's lid closed.** Right-click Splitframe's icon next to the clock and tick **Keep working with the lid closed** (Windows and Linux). It counts only while a tablet or phone is connected; a minute after it disconnects, a closed laptop goes to sleep. Don't carry it in a bag while connected: it can get hot.
- **The computer doesn't fall asleep while a tablet or phone is connected.**
- **Linux: the tablet no longer shows a part of the main screen.** Its monitor could lie partly on top of the other one.
- **The picture no longer stays blurry for a whole connection** when the network was slow just as the tablet connected, for example right after the computer woke up.
- **Windows: taps land in the right place after another monitor is turned off or moved** while the tablet is connected.
- **A new font, Public Sans,** in the app and on the computer program's pages. In Ukrainian, Russian and Japanese the app uses your device's own font, as Public Sans doesn't have those letters.

### [0.17.6](https://github.com/Daniilique/Splitframe/releases/tag/v0.17.6) (2026-12-30)

- **App: a button for the download page on the main screen.** "Get Splitframe for your computer" opens **daniilique.github.io**.

### [0.17.5](https://github.com/Daniilique/Splitframe/releases/tag/v0.17.5) (2026-12-30)

- **App: it says where to get Splitframe for your computer.** Until the first computer is paired, the main screen shows the download page's address, **daniilique.github.io**, and can send you the link. It's in the app's Settings too.

### [0.17.4](https://github.com/Daniilique/Splitframe/releases/tag/v0.17.4) (2026-12-29)

- **App: the main screen lists all touch gestures.** For example, tap with three fingers for the keyboard, or drag with two fingers to scroll.

### [0.17.3](https://github.com/Daniilique/Splitframe/releases/tag/v0.17.3) (2026-12-29)

- **App: the three-finger tap for the keyboard works more reliably.** It used to need three fingers landing almost at once, held still and lifted quickly. Now fingers may land one after another, slide a little and stay longer. A swipe with three fingers no longer opens the keyboard.

### [0.17.2](https://github.com/Daniilique/Splitframe/releases/tag/v0.17.2) (2026-12-29)

- **App: the keyboard no longer covers the PC address.** When you type an address under **Enter an address**, the page now moves up, so the address, the port and the **Connect** button stay visible above the keyboard.

### [0.17.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.17.1) (2026-12-29)

- **Windows: the extra monitor goes away when the tablet disconnects.** It used to stay, so windows and the mouse pointer could end up on a screen nobody could see. Now it turns off about 5 seconds after the tablet leaves, or when you quit Splitframe, and comes back in the same place when a tablet connects. To keep it on, use the option `--keep-monitor`.

### [0.17.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.17.0) (2026-12-29)

- **Mac: pen pressure.** A stylus now works as a drawing pen on a Mac too, with pressure, tilt, side button and eraser. See [Mac](#mac-experimental).
- **The app speaks of PCs and Macs:** its pen setting is now called **Drawing pen** instead of **Windows Ink**, as it works on Windows, Linux and Macs. If you had chosen **Mouse**, it stays that way.

### [0.16.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.16.0) (2026-12-29)

- **Windows: the pen works wherever the tablet's screen is.** With the tablet's screen to the left of or above the main monitor in Windows' display settings, the pen did nothing, or drew in the wrong place, while fingers worked. For pressure in Krita, choose **Settings → Configure Krita → Tablet settings → Windows 8+ Pointer Input (Windows Ink)**, click **OK**, then close Krita completely and open it again.
- **Linux: an icon next to the clock**, as on Windows. Click it for the status page; its menu shows whether a tablet is connected and has the options, the log and *Quit Splitframe*. Clicking a notification, such as the one asking to allow a new tablet, now opens the status page too.
- **Linux: an install package** (`.deb`) for Ubuntu and Kubuntu, on the release page. It installs what Splitframe needs, adds it to the application menu, starts it when you sign in, and includes the tablet's app. See [Linux](#linux-experimental).
- **Linux: pen pressure.** On KDE Plasma a stylus now works as a drawing pen, with pressure, tilt, side button and eraser. See [Pen pressure](#pen-pressure).
- **Mac: an app to download** (`.dmg`), for Macs with Apple chips and Intel. Drag it into Applications: it has an icon in the menu bar, can start when you sign in, and includes everything it needs, with the tablet's app. So far it's only been tested automatically, never with a real Mac and tablet, so please report what doesn't work. See [Mac](#mac-experimental).

### [0.15.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.15.0) (2026-12-28)

- **Macs (experimental):** a Mac can now be the PC, run from source, with a virtual monitor, touch, keyboard, sound and shared clipboard. It needs macOS 13 or newer. So far it's only been tested automatically, never with a real tablet, so please report what doesn't work. See [Mac](#mac-experimental).

### [0.14.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.14.0) (2026-12-27)

- **Linux PCs (experimental):** a Linux PC can now be the PC, run from source, with a virtual monitor, touch, keyboard, sound and shared clipboard. It's only been tested on KDE Plasma so far. See [Linux](#linux-experimental).
- **Tablets with a very sharp screen can connect:** on some tablets (for example the Lenovo Idea Tab), the screen has more pixels than the video decoder can handle, and the app kept reconnecting without ever showing a picture. It now asks the PC for a slightly smaller picture and scales it up.
- **Fixed endless reconnecting:** after disconnecting with sound on, the app could get stuck trying to connect until it was restarted.

### [0.13.5](https://github.com/Daniilique/Splitframe/releases/tag/v0.13.5) (2026-12-25)

- **A clearer connecting screen:** while the app connects (or reconnects), it shows an animation of the picture on its way from the PC to the tablet, the PC's name, and, when a try fails, why in plain words (for example "isn't answering. Is Splitframe running on it?") instead of a system error and "Retrying…". The pairing code is shown larger.

### [0.13.4](https://github.com/Daniilique/Splitframe/releases/tag/v0.13.4) (2026-12-25)

- **The app's screens use the room on tablets:** held sideways (or a phone on its side), the connect screen and the settings show two columns, and on a tablet each PC's *Connect* button sits beside its name. Phones held upright look as before.

### [0.13.3](https://github.com/Daniilique/Splitframe/releases/tag/v0.13.3) (2026-12-25)

- **No more frozen picture when the PC goes away without a word** (asleep, switched off, off the network): after 10 seconds of silence the app says the PC stopped answering and reconnects by itself when it's back.
- **Mouse buttons no longer stay pressed on the PC** if the connection drops in the middle of a touch drag.
- **Pen set to Mouse:** lifting the pen no longer switches the PC to a Windows Ink pen for a moment.
- **The PC's sound can't stop the picture:** if the tablet can't play the PC's sound format, the stream goes on without sound instead of failing to start. On the PC, a missing sound device no longer fills the activity list with a message every second.
- **Back closes the on-screen keyboard and the key bar together**, also on Android 8 to 10, where the key bar used to stay on screen.
- **PCs paired over USB show their real name** under *Paired PCs* in the app, not "this PC" (needs this version on the PC too).
- With `--no-clipboard`, the PC now tells the tablet that the clipboard isn't shared, so the tablet stops sending what's copied on it.
- Passwords that password managers mark as private stay on the tablet on Android 12 and older too, not only on Android 13 and later.
- The frame-rate note in the app's settings shows the screen's fastest rate, the one *Auto* uses, on screens that change their rate.
- Turning the tablet keeps an address you're typing, closes open choice dialogs properly, and no longer stops an update you started with *Update available*. Switching the tablet's dark mode no longer restarts the stream.
- The PC: a damaged virtual-display settings file no longer ends the connection (it streams at the current size); touch no longer waits behind video on a slow network; at most 3 pairing requests wait at once, one per device; the status page's *Stop Splitframe* button works when Splitframe runs without its tray icon; a console pairing answer goes to the right request.
- The README's License section uses the current name and install folder.

### [0.13.2](https://github.com/Daniilique/Splitframe/releases/tag/v0.13.2) (2026-12-25)

- The app's titles and name now use the Space Grotesk font, as in the design, instead of the phone's standard font.

### [0.13.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.13.1) (2026-12-25)

- **The PC's status page has the new look too:** rounded cards, sentence-case titles, and red only for what needs attention, matching the app. It still follows Windows' dark or light mode. The page tablets open to download the app matches as well.

### [0.13.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.13.0) (2026-12-25)

- **A calmer, cleaner look for the app.** Rounded cards, red only for the button that matters, proper switches and choice bars, clear icons, and a settings screen grouped into Display, While connected and Paired PCs. Long explanations moved into the choice dialogs. The light theme got the same treatment.
- Each PC found on Wi-Fi now shows whether it's paired, with its own **Connect** button.

### [0.12.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.12.1) (2026-12-24)

- On a phone, the app's settings say "phone" instead of "tablet", and the portrait hint shows the screen's own resolution.

### [0.12.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.12.0) (2026-12-24)

- The privacy policy has its own page, [PRIVACY.md](PRIVACY.md), which also covers the app from Google Play.
- Google Play store materials: the listing text, icon, feature graphic and screenshots in `fastlane/`, and a guide to Play Console's forms in [packaging/play/](packaging/play/README.md).

### [0.11.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.11.0) (2026-12-24)

- **A safe first install by QR code.** The QR code on the PC's status page now downloads the app from Splitframe's release on GitHub, over an encrypted connection, so nothing on the network can swap it. Before, it led to the PC's own download, which isn't encrypted. The PC checks that its copy of the app is that exact file first.
- The PC's address still works for tablets without internet, and the status page says when to use it.

### [0.10.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.10.0) (2026-12-24)

- **Shared clipboard.** While the tablet is connected, text you copy on the PC can be pasted on the tablet, and text copied on the tablet can be pasted on the PC. It travels inside the encrypted connection, and isn't stored or logged. Text that an app marks as private, such as a password from a password manager, isn't shared. Turn it off in the app's settings (*Share copied text with the PC*) or with the PC's `--no-clipboard` option.
- Update both sides: the clipboard needs 0.10 on the PC and on the tablet. Each still works with the other's 0.9, without it.
- The app no longer loses its place in the stream if the PC sends a kind of message it doesn't know.

### [0.9.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.9.0) (2026-12-24)

- **Checked updates over Wi-Fi.** The app's **Update available** button now downloads the update itself and installs it only if it's signed with the same key as the app. Before, the browser downloaded it from the PC over plain HTTP, and someone on the network could swap it; Android refused a swapped update with "App not installed", which tempted people to uninstall the app and try again. Now a swapped file is turned down with a clear reason. The first time, Android asks you to let Splitframe install apps.
- No more browser for updates: no "download anyway" warnings, and the browser no longer needs permission to install apps.
- The PC's status page says to install over USB on a network you don't trust, since the first download from the QR code can't be checked.
- Getting 0.9.0 itself over Wi-Fi still goes through the browser, as before: the checked updates start with the next version. The new app checks updates from older PCs too.

### [0.8.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.8.0) (2026-12-24)

- **Automatic frame rate.** With frame rate on *Auto* (the default), the PC sends no more frames than the tablet's screen shows, and fewer when its decoder can't keep up, so a slow tablet at a large resolution stays live instead of falling behind. The switch happens without a pause. The tablet remembers that rate for its resolution for a week, so the next connection starts there, and the stats overlay shows it.
- Works with 0.7 on the other side, without automatic frame rate. Update both for the full effect: over USB the PC updates the app by itself.

### [0.7.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.7.1) (2026-12-24)

- The PC no longer installs its copy of the app over USB on a tablet whose app came from Google Play. Updates for that app come from Play.
- On Android 16 and later, tablets ignore an app's fixed orientation. There the stream now follows how you hold the tablet, as with auto-rotate. Before, a landscape setting held in portrait asked the PC for a landscape monitor and showed it small, with black bars.
- Turning the tablet with auto-rotate now reconnects once, in about a second. Before, the old connection's video decoder could stay attached to the screen, and the app retried for several seconds until it was freed.
- The app is built for Android 16 (API 36).

### [0.7.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.7.0) (2026-12-23)

- **Automatic quality.** With video quality on *Auto* (the default), the PC lowers the bitrate by itself when the network can't keep up, and tries higher again later. Before, it could only skip frames. The switch happens at a keyframe, without a pause. The stats overlay shows the bitrate it picked, and the PC's status page shows it too.
- When the tablet is over a second behind, it drops frames up to the next keyframe to catch up. Before, a tablet that decodes slower than the frames came, or a full Wi-Fi buffer, could leave it many seconds behind.
- The tip about a slow connection now suggests *Auto* video quality when a fixed one is set.
- Works with 0.6.0 on the other side, without automatic quality's lag reports. Update both for the full effect: over USB the PC updates the app by itself.

### [0.6.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.6.0) (2026-12-23)

- **Update both sides.** An app from before 0.6.0 can't connect to a PC with 0.6.0, and the other way round. Over USB, the PC updates the app by itself; over Wi-Fi, the app offers the update. The PC's log says when an old app tries to connect.
- **Encryption and pairing.** Everything between the PC and the tablet is now encrypted (TLS), and the PC streams only to tablets it has paired with.
  - A new tablet pairs the first time it connects. Over USB that happens by itself. Over Wi-Fi, the PC's status page asks you to allow it, and both screens show the same 6-digit code.
  - The PC's status page lists paired tablets, with *Forget*. The app's settings list paired PCs.
- **Lower latency.**
  - If the network can't keep up, the PC now skips ahead to stay live. Before, the delay kept growing, by seconds. The app suggests a lower video quality when this happens.
  - The tablet turns off Wi-Fi power saving while streaming (a low-latency Wi-Fi lock).
  - It switches on the decoder's own low-latency mode on Qualcomm, Samsung Exynos, MediaTek, Huawei and Amlogic chips, and asks for the screen's fastest refresh rate (90 or 120 Hz).
  - After a hiccup, it shows only the newest frame instead of playing the backlog.
  - The latency in the stats overlay now includes any waiting on the PC.
- **Easier to trust.**
  - The firewall rules now cover only Splitframe's own Python, on its two ports. Before, the bundled Python was allowed on any port, and any program on Splitframe's ports.
  - Each release file comes with a signed record of where it was built, checked with `gh attestation verify`.
  - The PC's status page and log show Splitframe's version, and so does *Settings > about* in the app.

### [0.5.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.5.1) (2026-12-23)

- **UltraDisplay is now called Splitframe**, everywhere: the app, the PC program, the setup, the files and the GitHub repository. The app has a new Android ID, `dev.splitframe`.
  - The Splitframe setup removes UltraDisplay from the PC first and keeps its options.
  - Over USB, the PC replaces the UltraDisplay app on the tablet. Over Wi-Fi, UltraDisplay still finds the PC and offers Splitframe; uninstall UltraDisplay afterwards. See [Upgrade](#upgrade).
- **The PC's status page has the new look** (Metro meets noir: black, white and blood red, heavy condensed titles). It follows Windows' dark or light mode.
- The download page the tablet opens has the new look too, and follows the tablet's dark or light mode.
- A new red-and-black icon for the PC: the icon next to the clock, notifications, shortcuts and the setup.
- An options file line can end with a comment (`--bitrate 30M  # for the tablet`). Before, the comment became extra options and the PC program wouldn't start.
- README: new screenshots with the new name: the app, the status page (dark and light), the icon, a notification and the menu.

### [0.5.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.5.0) (2026-12-23)

- **A new look: Metro meets noir.** Stark black, white and blood red; heavy condensed uppercase titles over a red bar; flat square tiles with a red edge; red slashes before headings. A new red-and-black app icon.
- **A light theme** ("paper"): *Settings → theme*. Dark stays the default.
- The disconnect button and the tips on the stream match the new look.
- README: new screenshots of the app, and the light theme.

### [0.4.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.4.1) (2026-12-23)

- **A disconnect button** on the stream: it shows while connecting, for a few seconds once the picture appears, and when you swipe in from the top edge. The keyboard's key bar has a **Disconnect** key too.
- README: screenshots of the pen setting and the disconnect button, and the key bar's new key.

### [0.4.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.4.0) (2026-12-23)

- **The app is signed with a new, secret release key.** The old key was in the repository, which is now public, so anyone could have built an app that installs as an UltraDisplay update. **Updating from an older version needs the old app removed once:** over USB the PC does it by itself; over Wi-Fi, uninstall UltraDisplay on the tablet when Android says *App not installed*, then install again (see [Upgrade](#upgrade)). The app's settings go back to the defaults.
- Over USB, the PC replaces an app signed with a different key, instead of failing to update it.
- The PC's download page explains what to do when Android refuses an update.
- Releases check that the app is signed with the release key before they're published.
- The repository is public. README: a new header with badges and a screenshot, *Highlights*, *How it's built*, and issues, pull requests and security reports open to everyone.

### [0.3.6](https://github.com/Daniilique/Splitframe/releases/tag/v0.3.6) (2026-12-23)

- **Pen as a mouse:** a new **pen** setting in the app. **Mouse** makes the pen drive the mouse, for apps that ignore the simulated Windows Ink pen (such as Photoshop in some setups).
- Pens that report an unknown tool type are now recognized as pens.
- The log records the first pen strokes and their pressure, to help with pen problems.

### [0.3.5](https://github.com/Daniilique/Splitframe/releases/tag/v0.3.5) (2026-12-23)

- Release notes start with direct download links for the Windows setup and the app.
- README: a download link at the top and in Install, Upgrade and Troubleshooting.

### [0.3.4](https://github.com/Daniilique/Splitframe/releases/tag/v0.3.4) (2026-12-23)

- README: a screenshot of the on-screen keyboard and the key bar.

### [0.3.3](https://github.com/Daniilique/Splitframe/releases/tag/v0.3.3) (2026-12-23)

- README: a screenshot of the stream screen with the stats overlay.

### [0.3.2](https://github.com/Daniilique/Splitframe/releases/tag/v0.3.2) (2026-12-23)

- README: screenshots of the tablet app's connect and settings screens.

### [0.3.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.3.1) (2026-12-23)

- README: screenshots of the icon next to the clock, its menu, a notification and the status page.

### [0.3.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.3.0) (2026-12-23)

- PC: no more console window. UltraDisplay runs as an icon next to the clock. Its status page in the browser shows the QR code for the tablet, the connected tablet, USB tablets, warnings and recent activity. Its menu has *Options...*, *Open log* and *Quit*. Windows notifications say when a tablet connects or something needs you.
- PC: options are kept in `%LOCALAPPDATA%\UltraDisplay\options.txt`, and the log in `UltraDisplay.log` next to it. `UltraDisplay.cmd` still runs UltraDisplay in a console.
- PC: starting UltraDisplay from the Start menu while it's running opens its status page instead of failing with "Port 8790 is already in use".
- Tablet: a new look in the Metro style: flat, square tiles for the PCs and settings, large light headings, and square on/off switches and choices.

### [0.2.14](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.14) (2026-12-23)

- README: a roadmap: what's planned next, later, and not at all.

### [0.2.13](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.13) (2026-12-23)

- README: acknowledgements for the projects UltraDisplay builds on.

### [0.2.12](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.12) (2026-12-23)

- README: a support section: what's supported and where to get help.

### [0.2.11](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.11) (2026-12-23)

- README: a security policy: which versions get fixes, how to report a vulnerability privately, and the known limitations.

### [0.2.10](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.10) (2026-12-23)

- README: a code of conduct, and how to report a problem with someone's behavior.

### [0.2.9](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.9) (2026-12-23)

- README: a contributing guide: how to report a problem and how to send a change.

### [0.2.8](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.8) (2026-12-23)

- README: a changelog listing every release, newest first. The release steps now say to update it before tagging.

### [0.2.7](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.7) (2026-12-23)

- UltraDisplay is now under the MIT License. The README has a License section listing the software the setup includes (Python, FFmpeg, adb, Virtual Display Driver) and their licenses.
- Setup: also installs UltraDisplay's license (`C:\Program Files\UltraDisplay\LICENSE.txt`) and the Virtual Display Driver's license, which goes in `C:\Program Files\UltraDisplay\licenses` next to the FFmpeg and adb ones (Python's is in `python\LICENSE.txt`).

### [0.2.6](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.6) (2026-12-23)

- README: a privacy policy. UltraDisplay collects and sends no data; the policy says what travels between the PC and the tablet, what each side stores, and which other software is involved.

### [0.2.5](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.5) (2026-12-23)

- README: an FAQ covering supported devices, safety on the network (no encryption or password, so private networks only), USB or Wi-Fi, mirroring, resolution and frame rate, the stylus, sound, and where things are installed.

### [0.2.4](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.4) (2026-12-23)

- PC: a second copy of UltraDisplay no longer shares the port silently with the first (on Windows both ran, and connections went to either). It now stops with "Port 8790 is already in use. Is UltraDisplay already running?".
- README: troubleshooting grouped by stage, with new steps for installing on the PC, getting the app onto the tablet (USB detection, "Allow" prompts, the QR address) and the Update button.

### [0.2.3](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.3) (2026-12-23)

- README: uninstall steps for the PC and the tablet, including installs made with the old `install.cmd`.

### [0.2.2](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.2) (2026-12-23)

- README: upgrade steps for the PC and the tablet, and a tip for "App not installed" when updating the app by hand.

### [0.2.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.1) (2026-12-23)

- Release notes now start with the change list from the version tag, so each release says what changed. No changes to the app or the PC setup.

### [0.2.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.2.0) (2026-12-23)

- One-file Windows setup (`UltraDisplay-Setup-0.2.0.exe`) with Python, FFmpeg, adb and the Virtual Display Driver built in; the driver installs silently. Replaces `install.ps1`/`install.cmd`.
- Tablets get the app from the PC: a download page and QR code over Wi-Fi, automatic install and update over USB, and an Update button in the app.
- The PC streams the virtual display by default and warns when the network is set to Public.
- App icon.

### [0.1.1](https://github.com/Daniilique/Splitframe/releases/tag/v0.1.1) (2026-12-23)

- PC: a tablet connecting right after UltraDisplay starts is answered at once (no ~5 s wait).
- PC: no more misleading ffmpeg/disconnect log lines for connections that never say hello.
- PC: no SyntaxWarning on Python 3.12+.
- Automatic checks on GitHub for the Windows host (lint, unit tests, streaming smoke test, installer parse).

### [0.1.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.1.0) (2026-12-22)

First release: use an Android tablet as a second monitor for a Windows PC.

- Streams a monitor (the Virtual Display Driver's extra monitor, or a mirrored one) as low-latency H.264, over USB or Wi-Fi.
- Finds PCs on Wi-Fi automatically.
- Touch controls the mouse; a stylus works as a Windows Ink pen with pressure and tilt; the tablet's keyboard types on the PC.
- Plays the PC's sound on the tablet.
- Sets the virtual monitor's resolution to match the tablet, including portrait.
- Settings for frame rate, video quality, orientation and sound; an optional stats overlay (fps and latency).
- Windows host with an installer script (`install.cmd`).

## Acknowledgements

Splitframe is small because it stands on other people's work. Thank you to:

- **[SuperDisplay](https://superdisplay.app/)**, whose app showed how good a tablet can be as a second monitor, and inspired this project. Splitframe isn't affiliated with it.
- **[Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver)**, which gives Windows the extra monitor that Splitframe streams; and the **[SignPath Foundation](https://signpath.org/)**, whose free code signing for open-source projects lets that driver install without warnings.
- **[FFmpeg](https://ffmpeg.org/)**, which captures the screen with `ddagrab` and encodes the video; and **[gyan.dev](https://www.gyan.dev/ffmpeg/builds/)**, for the Windows builds the setup includes.
- **[Python](https://www.python.org/)**, whose standard library is all the PC side needs, and whose embeddable package lets the setup bring its own copy.
- **[Android Platform-Tools](https://developer.android.com/tools/releases/platform-tools)** (adb), which carries the USB connection and installs the app on the tablet; and Android's `MediaCodec`, which decodes the video with low latency.
- **[Inno Setup](https://jrsoftware.org/isinfo.php)**, which builds the Windows setup program.
- **[python-qrcode](https://github.com/lincolnloop/python-qrcode)**, used to check that Splitframe's own QR codes are correct.
- **[Ruff](https://github.com/astral-sh/ruff)**, which lints the host, and **GitHub Actions**, which builds, tests and publishes every release.

The licenses of the software the setup includes are listed under [License](#license).

## License

Splitframe's own code (the Android app, the PC host and the setup scripts) is under the [MIT License](LICENSE). Copyright (c) 2026 Daniilique.
You may use, change and share it, including in other projects, as long as you keep the copyright notice and the license text. It comes with no warranty.

The Windows setup also includes other projects' software, each under its own license.
The setup installs their license texts with them: in `C:\Program Files\Splitframe\licenses`, and Python's in `python\LICENSE.txt`.

| Included software | License | Where it comes from |
|---|---|---|
| Python (embeddable package) | [Python Software Foundation License](https://docs.python.org/3/license.html) | [python.org](https://www.python.org/downloads/windows/) |
| FFmpeg ("essentials" build by gyan.dev) | [GNU GPL v3](https://www.gnu.org/licenses/gpl-3.0.html) | [gyan.dev](https://www.gyan.dev/ffmpeg/builds/). Source code: [FFmpeg](https://github.com/FFmpeg/FFmpeg); the build's README names the exact commit |
| adb (Android SDK Platform-Tools) | [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) and others, listed in its NOTICE file | [developer.android.com](https://developer.android.com/tools/releases/platform-tools) |
| Virtual Display Driver | [MIT License](https://github.com/VirtualDrivers/Virtual-Display-Driver/blob/master/LICENSE) | [VirtualDrivers/Virtual-Display-Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver) |

FFmpeg and adb are separate programs that Splitframe runs; the MIT License above doesn't change their licenses.

The Android app and the computer program include the [Public Sans](https://github.com/uswds/public-sans) font, for their texts and pages, under the [SIL Open Font License 1.1](android/app/src/main/assets/fonts/OFL.txt); the license text is inside both with the font.

