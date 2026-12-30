# Splitframe privacy policy

*Last updated: December 30, 2026. Changes to this policy are recorded in this repository's history.*

Splitframe is a program for a PC or Mac and an Android app that together turn an Android tablet or phone into a second monitor for that computer. It's made by Daniilique, a single developer, as a personal project (https://github.com/Daniilique/Splitframe).

**Splitframe doesn't collect, send or sell any personal data.** It has no accounts, no ads, no analytics and no crash reporting, and it never contacts the developer or any online service.
Everything it does stays between your own PC and your own tablet, over your own network or a USB cable. The developer never receives any of it.

This policy covers the Android app (from Google Play or from GitHub) and the program on the computer, which this policy calls "the PC": on Windows or (as an experiment) Linux or a Mac.

## What travels between the PC and the tablet

Only while the two are connected, and only between them:

- **From the PC to the tablet:** the picture of the streamed monitor, the PC's sound (if *Play the PC's sound* is on), the PC's name, and text you copy on the PC (if *Share copied text* is on).
  The PC also hands out the Android app, at `http://<PC>:8790/` and over USB.
- **From the tablet to the PC:**
  - the tablet's maker and model name, screen size and density, and your stream settings;
  - your touches, stylus movements and typing, so the PC can act on them;
  - text you copy on the tablet, if *Share copied text* is on (text that an app marks as sensitive, such as a password, isn't shared);
  - small timing messages, used for the stats overlay.

All of it is encrypted (TLS), and the PC streams only to tablets it has paired with.
Two things aren't encrypted: discovery (the tablet's search for PCs on your network, and each PC's name in reply), and the app download from the PC.
The app from GitHub can update itself from the PC over Wi-Fi; it installs an update only if it's signed by the same developer key. The app from Google Play doesn't do that: Google Play updates it.

## What is stored

- **On the tablet:** your app settings, the address of the PC you last connected to, a random ID for the tablet, a secret for each PC it has paired with, and the time of the last clip it shared (not its text). They stay on the tablet and aren't included in Google's cloud backups (moving to a new tablet with a cable or direct transfer may still copy them). Uninstalling the app deletes them.
- **On the PC:**
  - the virtual monitor's settings, including the resolutions your tablets used, in `C:\VirtualDisplayDriver`;
  - a record of what the setup did, in `C:\Program Files\Splitframe\setup.log`;
  - a log of what Splitframe did, in `%LOCALAPPDATA%\Splitframe\Splitframe.log` (and the previous run's, in `Splitframe.old.log`). It includes the PC's network addresses and the name, network address and screen size of each tablet that connected. Each start replaces the older log, and only you (and the PC's administrators) can read it;
  - your options, if you set any, in `%LOCALAPPDATA%\Splitframe\options.txt`;
  - the PC's encryption key, in `%LOCALAPPDATA%\Splitframe\identity`, and the paired tablets (each one's name, random ID, a hash of its secret, and when it last connected), in `%LOCALAPPDATA%\Splitframe\pairings.json`.

  On a Linux PC, the log, options, encryption key and paired tablets are in `~/.local/share/splitframe` instead. That folder also has the desktop's permission to share a virtual screen, so it doesn't ask each time, and the address of the status page.
  On a Mac, the encryption key and paired tablets are in `~/Library/Application Support/Splitframe`. The log is only shown in the Terminal window.

  The log doesn't record what you type or touch, what you copy, or what's on the screen. Uninstalling Splitframe from the PC removes the program; you can delete the folders above to remove everything else.

## Permissions the Android app uses

- **Network access**, to find your PC and connect to it. The app connects only to PCs on your own network, or to your PC over USB.
- **Keep the Wi-Fi awake** and **keep the screen on**, so the stream doesn't stutter or turn off while you use it.
- **Install apps** (the GitHub version only), to install updates it downloads from your PC.

The app doesn't use your location, contacts, camera, microphone, files or accounts.

## Other software and services

- The Windows setup includes Python, FFmpeg, adb and the Virtual Display Driver. They run only on your PC, and Splitframe doesn't make them contact the internet.
- The app's button for the download page opens daniilique.github.io in your browser, only when you tap it. GitHub hosts that page and sees your internet address, as with any website.
- The QR code on the PC's status page is a link to the app on Splitframe's GitHub release page. Scanning it makes the tablet download the app from GitHub, which sees the tablet's internet address, as with any download. Splitframe itself sends GitHub nothing.
- Downloading Splitframe from GitHub is covered by GitHub's privacy policy, and installing it from Google Play by Google's.

## Children

Splitframe isn't directed at children, and it collects no data from anyone.

## Changes

If this policy changes, the new version is published here with a new date at the top. The history of every change is in this repository.

## Contact

For questions about this policy, open an issue at https://github.com/Daniilique/Splitframe/issues.
