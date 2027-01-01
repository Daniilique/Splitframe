# Splitframe: context for development

Claude Code reads this file automatically. It's the handover from the earlier development on a Mac
(up to release 0.13.5, December 25, 2026) to development on a Windows PC. The [README](README.md) is the
user documentation and the reference for building, releasing, the protocol and the checks. This file
adds how the work is done, what's in progress, and what not to break.

## What it is

Splitframe turns an Android tablet (or phone) into a second monitor for a Windows PC, over USB or Wi-Fi,
with touch, pen, keyboard, sound and a shared clipboard. It was called **UltraDisplay** until 0.5.0.

- Repository: https://github.com/Daniilique/Splitframe (public, MIT). Owner on GitHub: **Daniilique**.
- Single developer, personal project. Releases are on GitHub; the Windows setup is also being submitted
  to winget, and the app is being prepared for Google Play.

| Path | What |
|---|---|
| [host/splitframe_host.py](host/splitframe_host.py) | The whole Windows host, one file, **Python 3.8+ standard library only** (ctypes for Win32). Capture with ffmpeg `ddagrab`, H.264 on the GPU, audio by WASAPI loopback, input by `SendInput` and synthetic pen, the tray icon and status page, discovery, app download, pairing, clipboard. |
| [host/splitframe_linux.py](host/splitframe_linux.py) | What the host needs on Linux only (experimental, tested on KDE Plasma): virtual monitor and input through the desktop's portals, capture with PyGObject and GStreamer, sound with `parec`, clipboard through Klipper. The Windows setup doesn't ship it, so the host imports it only on Linux. [install-linux.sh](host/installer/install-linux.sh) adds the menu icon and autostart. |
| [host/splitframe_linux_pen.py](host/splitframe_linux_pen.py) | The Linux pen with pressure: a virtual pen made with uinput, tied to the tablet's monitor through KWin. Needs [70-splitframe.rules](host/installer/70-splitframe.rules). `pen_device.py` (CI, needs root) checks it with libinput; don't run it on a desktop in use. |
| [host/splitframe_linux_tray.py](host/splitframe_linux_tray.py) | The Linux icon next to the clock, its menu and clickable notifications, over D-Bus (StatusNotifierItem, dbusmenu). `test_linux_tray.py` tests it on a private D-Bus; it's skipped without PyGObject (CI runs it in the Linux package job). |
| [host/splitframe_mac.py](host/splitframe_mac.py), [host/mac/](host/mac) | What the host needs on a Mac only (experimental, tested on GitHub's Macs and tried on one real Mac): a Swift helper (`build.sh`) that adds the virtual monitor (`CGVirtualDisplay`, undocumented), captures picture and sound, posts input and serves the clipboard, and the Python that runs it. Not in the Windows setup. The same Swift program is Splitframe.app's menu bar icon ([App.swift](host/mac/App.swift)); [splitframe_mac_tray.py](host/splitframe_mac_tray.py) is the host's side of it. |
| [host/splitframe_capture.py](host/splitframe_capture.py) | What the Linux and Mac capture share: feeding frames to ffmpeg at a steady rate. |
| [host/splitframe_power.py](host/splitframe_power.py) | No sleep while a tablet is connected, and the choice to work with the lid closed: Windows, KDE, systemd; on a Mac only the first. |
| [host/splitframe_security.py](host/splitframe_security.py) | TLS identity in pure Python (P-256 key, self-signed certificate), used for pairing. |
| [host/fonts/](host/fonts) | Public Sans, the font of the status page and the app's download page. The app has its own copy in `assets/fonts`, the website another. It has no Cyrillic or Japanese letters, so those languages use the system font (`Metro.loadFonts`, and `--font` on the website). |
| [host/tests/](host/tests) | `test_host.py`, `test_security.py`, `test_power.py` (unit tests); `smoke_stream.py`, `slow_link.py`, `decode_limit.py`, `clipboard_share.py` (end-to-end, start the real host). |
| [host/installer/](host/installer) | `build.ps1` builds `Splitframe-Setup-<v>.exe` with Inno Setup (Python embeddable, FFmpeg, adb, Virtual Display Driver, each pinned by URL and SHA-256). `system.ps1` is the admin part (driver, firewall). `build-deb.sh` builds the Linux package, `Splitframe-<v>.deb`; `build-mac.sh` builds the Mac app, `Splitframe-<v>.dmg`. |
| [android/](android) | The app, Kotlin, package `dev.splitframe`, **no AndroidX and no libraries** (except Google Play Billing in the play build); the UI is drawn in code ([Metro.kt](android/app/src/main/java/dev/splitframe/Metro.kt)). minSdk 26, targetSdk/compileSdk 36, AGP 8.10.1, Kotlin 2.1.0, Gradle 8.11.1, JDK 17. |
| [packaging/winget/manifest.py](packaging/winget/manifest.py) | Writes the winget manifests from a release's setup file. |
| [packaging/play/](packaging/play) | Google Play: [README.md](packaging/play/README.md) (the Play Console guide) and the art's HTML sources. |
| [fastlane/metadata/android/en-US/](fastlane/metadata/android/en-US) | The Play store listing: texts, icon, feature graphic, screenshots. The folders next to it hold the texts in the other languages. |
| https://daniilique.github.io | The public download page for the computer program. Its own repository, `Daniilique/Daniilique.github.io` (GitHub Pages from `main`). The app and the store listing give this address, so keep it working. It finds the newest release by itself, by the file names `Splitframe-Setup-X.exe`, `Splitframe-X.dmg` and `Splitframe-X.deb`. |
| https://daniilique.github.io/privacy.html | The privacy policy (the URL given to Play and winget), in the website's repository: the only full copy. [PRIVACY.md](PRIVACY.md) just points there, and the README has a summary. |
| [.github/workflows/](.github/workflows) | `android.yml` (push to main touching `android/**`), `host.yml` (touching `host/**` or `packaging/**`), `mac.yml` (any branch, touching `host/**`: the helper and [screen_stream.py](host/tests/screen_stream.py) on GitHub's Macs), `release.yml` (tags `v*`), `winget.yml` (manual). |

## Setting up the Windows PC

1. **Clone:** `git clone https://github.com/Daniilique/Splitframe.git`
2. **Commit identity, only in this repository** (commits must be by Daniilique, not by any other
   account that may be the computer's global git identity, such as a work account):
   ```
   git config user.name "Daniilique"
   git config user.email "72324465+Daniilique@users.noreply.github.com"
   ```
   Check with `git log -1 --format="%an <%ae>"` after the first commit. Don't change the global git config.
3. **GitHub CLI:** `gh auth login` as **Daniilique** (needed for pushing over HTTPS, watching runs,
   downloading releases and artifacts, and the winget PR). If `gh` has other accounts logged in, don't
   switch the active account; use `GH_TOKEN=$(gh auth token --user Daniilique) gh ...` per command.
4. **Tools:**
   - Python 3.8 or newer (CI also uses 3.13). The host needs no packages.
   - FFmpeg 6.0+ with `ddagrab` on PATH, e.g. `winget install Gyan.FFmpeg` (for running the host and the end-to-end tests).
   - Android Studio (or the command-line SDK) with SDK platform 36 and JDK 17; `adb` on PATH.
     `android/local.properties` (ignored by git) gets `sdk.dir`; Android Studio writes it.
   - `uv` (for `uvx ruff@0.17.8` and `uvx --from actionlint-py actionlint`), or `pip install ruff==0.17.8`.
   - Inno Setup 6: only to build the setup locally. `build.ps1` installs it with Chocolatey if missing.
5. **The release signing key is not needed for development.** CI signs releases from the repository's
   secrets (`RELEASE_KEYSTORE_BASE64`, `RELEASE_KEYSTORE_PASSWORD`, `RELEASE_KEY_ALIAS`; alias `release-key`).
   The owner's copy (folder `UltraDisplay-signing-key` in the Mac's home folder) is needed once, for Play's
   PEPK step. Move it only on an encrypted drive or similar, keep a second backup, and **never commit it,
   paste its password anywhere, or let an assistant read the password file.**
6. **Line endings:** `.gitattributes` keeps `*.cmd`/`*.bat` CRLF and `gradlew`/`*.sh` LF. Keep Git for
   Windows' default `core.autocrlf`.

The commands in this file are bash (Claude Code on Windows normally runs its shell commands in Git Bash). `build.ps1` needs PowerShell.

## Checks before every commit

Run what matches the change (CI runs the same):

```
python -m unittest discover -s host/tests             # unit tests; on Windows also the Windows-only ones
uvx ruff@0.17.8 check host packaging                  # lint (CI: ruff check host packaging)
python host/tests/smoke_stream.py --encoder libx264   # end-to-end, needs ffmpeg
python host/tests/clipboard_share.py                  # also decode_limit.py, slow_link.py, for those areas
(cd android && ./gradlew assembleDebug lintGithubDebug lintPlayDebug testPlayDebugUnitTest)   # cmd: gradlew.bat; expect 0 errors, 16 warnings (github) and 18 (play)
uvx --from actionlint-py actionlint                   # after editing a workflow
```

All from the repository root.

- On the Mac, 5 unit tests were skipped (the Windows-only ones). On Windows they run, so they're worth
  running locally before pushing host changes.
- The Android lint baseline is **0 errors, 16 warnings** for the github build and 18 for play. Don't add errors; a new warning needs a reason.
- After pushing, watch the runs (`gh run list -L 3`, `gh run watch <id> --exit-status`). Only the workflow
  whose paths changed runs.

## Rules that keep things working

**Compatibility between versions.** People mix old and new versions of the app and the host.
- A new **client → host** message type must only be sent when the host's `ok`/`paired` answer advertises it.
  Hosts before 0.7 stop reading input at a type they don't know. The host advertises features in
  `STREAM_FEATURES` (`lag_reports`, `decode_reports`, `clipboard`) in splitframe_host.py; add a key there.
- A new **host → client** packet type should only be sent when the hello asks for it (like `"clipboard": true`).
  The app skips unknown packet types, but older apps may not ask for or expect the data.
- `INPUT_SIZES` in the host gives each input type's payload size; type 10 (clipboard) has a 4-byte length then data.
- The README's *Protocol* section documents every message. Update it with any protocol change.
- Discovery also answers apps from before the rename (`ULTRADISPLAY?`); keep that.

**Versions.** Tag `vMAJOR.MINOR.PATCH` sets versionName and versionCode = MAJOR×10000 + MINOR×100 + PATCH
(0.12.1 → 1201). Minor and patch must stay below 100. Every release must have a higher version, or Android
won't install over the old app and Google Play rejects the upload.

**Two app builds** ([build.gradle.kts](android/app/build.gradle.kts)): `github` (GitHub release and the copy
the PC hands out; updates from the PC over Wi-Fi; `REQUEST_INSTALL_PACKAGES` and the update receiver live in
[src/github/AndroidManifest.xml](android/app/src/github/AndroidManifest.xml)) and `play` (no self-update, no
install permission; Play's policy forbids self-updates). Keep anything about installing apps out of
`src/main`. The play build's final manifest has only INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK and BILLING (plus a
private permission AndroidX declares for itself).

**The trial and purchase** are only in the play build (`src/play`: Unlock, Trial, Billing, UnlockActivity);
`src/github` has an `Unlock` that allows everything. 7 days from the first picture, then the one-time product
`full_version`. It's checked only when connecting, so a stream is never cut off, and a bought app keeps
working offline. The billing library's usage logs to Google are cut off in `src/play/AndroidManifest.xml`:
keep that when updating the library. The real purchase can only be tried with a product in Play Console.

**Where tablets get the app** is one switch, `ANDROID_APP` in [release.yml](.github/workflows/release.yml): `github` now (the
APK is in the release and the setups), `play` from the day the app is live on Google Play (no APK anywhere; `app.json` has
only `playUrl`). Decided December 30, 2026. The steps for that day are in packaging/play/README.md. Don't switch earlier.

**Privacy promises** (README and the policy on the website): no accounts, ads, analytics or crash reporting, and nothing
contacts the developer or online services. Don't add anything that sends data anywhere, or Play's Data
safety answers (packaging/play/README.md) and the policy become false. If data handling changes, update
the website's `privacy.html` (its date too) and the README's summary.

**The Windows monitor** (`TabletMonitor` in splitframe_host.py) is taken off the desktop while no tablet is
connected, only for the Virtual Display Driver, never when it's the main or only monitor or with `--output`.
[windows_monitor.py](host/tests/windows_monitor.py) checks it with the real driver in CI, where capturing it
isn't possible (no graphics card); it changes the display layout, so don't run it on a desktop in use.

**The lid** (splitframe_power.py). Windows and KDE have only a setting for what closing the lid does, so it's changed
while a tablet is connected and put back a minute after, when quitting or signing out, at the next start after a crash
(`lid.json` in the data folder holds the original), and by the Windows uninstaller. Keep every one of these: a laptop
that stays awake in a bag overheats. No check can close a real lid; try that by hand on Windows, KDE and GNOME.

**Wording.** User-facing text is plain English, short sentences, no jargon. On a phone the app says "phone":
where a text names the device, write it twice and choose with `SettingsActivity.perDevice(context, tablet, phone)`.

**No personal details** in the repository, commits, screenshots or anything sent to a service: no personal
or work email addresses, no real computer names (screenshots use `--pc-name`), no real desktop contents
(screenshots use `--test-image`).

**Ask the owner first** before anything public or hard to undo beyond the request: changing repository
visibility or settings, enabling GitHub Pages, posting comments on other repositories, publishing to stores.
Never post the Microsoft CLA agreement on the winget PR for the owner; they must do it themselves.

### Languages

- The app's texts are in `res/values/strings.xml` (`app/src/main` and `app/src/play`), never in the code. The other
  languages are next to it: uk, es (with the few words that differ in Spain in `values-es-rES`), pt (Brazilian, also for Portugal), de, fr, ja, ru.
  A new text needs all of them, or lint fails. Keep the forms of address: du, vous, tú, você, ви, вы, です/ます.
- Texts that say "tablet" or "phone" have a `_tablet` and a `_phone` version (`SettingsActivity.perDevice`).
- Still in English on purpose: the computer program (so the texts name its buttons *Allow* and *Refuse* in English),
  the update messages of the version from GitHub, the stats overlay, and the privacy policy.
- The listing (`fastlane/metadata/android/*`) and the download page (`texts.js` in its repository) are translated too.
  Change an English text there together with the others.

## Commits and the changelog

- Commit messages: a short summary line in plain English (e.g. "Shared clipboard", "Say \"phone\" on
  phones in the app's settings"), a blank line, then what and why in a few wrapped lines. When Claude
  writes the commit, add a `Co-Authored-By:` trailer for the Claude model, as Claude Code suggests.
- Work directly on `main` (single developer); push after the checks pass.
- Every user-visible change gets a bullet under **Unreleased** in the README's *Changelog*, written for
  users. When there's nothing, the section says "Nothing yet."

## Releasing (step by step)

The README's *Building and releasing* section has the details. The order used for every release so far:

1. In the README changelog, put the Unreleased bullets under a new heading, leaving "Nothing yet." under Unreleased:
   ```
   ### Unreleased

   Nothing yet.

   ### [0.13.0](https://github.com/Daniilique/Splitframe/releases/tag/v0.13.0) (YYYY-MM-DD)

   - ...bullets...
   ```
2. Commit as `Release 0.13.0`.
3. Annotated tag: title line `Splitframe 0.13.0`, blank line, the same bullets. Push the commit, then the tag:
   ```
   git tag -a v0.13.0 -m "Splitframe 0.13.0" -m "- First change.
   - Second change."
   git push && git push origin v0.13.0
   ```
4. Watch the **Release** run (jobs: Android app → Windows setup program → Publish).
5. Verify the published release:
   ```
   gh release download v0.13.0 -R Daniilique/Splitframe -D rel && cd rel
   sha256sum -c SHA256SUMS.txt
   gh attestation verify Splitframe-0.13.0.apk -R Daniilique/Splitframe
   gh attestation verify Splitframe-Setup-0.13.0.exe -R Daniilique/Splitframe
   "<sdk>/build-tools/<ver>/aapt2" dump badging Splitframe-0.13.0.apk | head -1      # versionCode 1300
   "<sdk>/build-tools/<ver>/apksigner" verify --print-certs Splitframe-0.13.0.apk    # (apksigner.bat on Windows)
   ```
   The certificate SHA-256 must equal [android/release-cert.sha256](android/release-cert.sha256)
   (`41dcd8f5a99780037eb28516188098bf91a5193e5c0e42c6ca9d3c1482fd0b4d`). The workflow also checks this,
   checks the Play bundle's signature, and after publishing checks the APK's download link (the QR code's target).
   The run's artifacts include **play-bundle** (the `.aab` for Play, signed with the release key).
6. Then, if the owner asks, update winget (next section).

## winget

The PR is **microsoft/winget-pkgs#515493** ("New package: Daniilique.Splitframe version 0.17.1"), from the
fork **Daniilique/winget-pkgs**, branch **`Daniilique.Splitframe-0.6.0`** (the name is from the first version;
keep it). It waits only on the owner signing the Microsoft CLA (label *Needs-CLA*): the owner comments
`@microsoft-github-policy-service agree` on the PR.

To move the open PR to a new version X (done this way for every release since 0.6.0):

1. `gh workflow run winget.yml -R Daniilique/Splitframe -f version=X`, wait for it (it validates the
   manifests and installs/uninstalls with them), then
   `gh run download <run id> -R Daniilique/Splitframe -n winget-manifests-X -D wg`.
   The artifact's top folder is `d/`: `wg/d/Daniilique/Splitframe/X/` with three YAML files.
2. Check `InstallerSha256` in the installer manifest equals the setup's line in the release's SHA256SUMS.txt.
3. Make **one** commit with the git data API on top of base commit
   **`1f7bb0325cdb2de02e4c8228c4b220cdf94c0c49`** (a winget-pkgs master commit):
   - tree: `base_tree` = that commit's tree, plus the three files at
     **`manifests/d/Daniilique/Splitframe/X/<file>`** (walk the folder that *contains* `d/`; once the
     `d/` was left out by mistake);
   - message: `New package: Daniilique.Splitframe version X`; parent: the base commit.
   - **Don't** build on the PR's previous commit, or the old version's manifests come back.
4. Force-update the branch: `gh api -X PATCH repos/Daniilique/winget-pkgs/git/refs/heads/Daniilique.Splitframe-0.6.0 -f sha=<commit> -F force=true`.
   Check with `gh api repos/Daniilique/winget-pkgs/compare/1f7bb03...<commit>`: 1 commit, 3 files, all under `manifests/d/`.
5. Update the PR's title and body to the new version: read the body with
   `gh pr view 515493 -R microsoft/winget-pkgs --json body -q .body`, replace the old version number
   (it appears 7 times), and `gh pr edit 515493 -R microsoft/winget-pkgs --title "New package: Daniilique.Splitframe version X" --body-file <file>`.

**After it merges:** add `winget install Daniilique.Splitframe` to the README's install section. Later
versions then need a new PR from a fresh branch on the current master, titled
`New version: Daniilique.Splitframe version X`.

Unsigned setups get SmartScreen warnings even through winget; code signing (e.g. SignPath Foundation, free
for open source; only the owner can apply) is what removes them.

## Google Play: where it stands

Decided (December 29, 2026): **free to install, everything works for 7 days, then a one-time purchase of
US$4.99**; no ads. The GitHub app stays free. The trial has to be in the first public release on Play, or
people who had it free would lose it.

Done (0.12.0 and 0.12.1): the listing in `fastlane/`, PRIVACY.md, the Play Console guide
[packaging/play/README.md](packaging/play/README.md) with every form answer, reviewer instructions, PEPK
steps and testing steps. 0.13.0 gave the app its "refined noir" look and new screenshots. 0.13.1 gave the PC's
status page the same look, 0.13.2 the Space Grotesk title font, 0.13.3 fixed bugs from a code review, 0.13.4 gave tablets two-column layouts, 0.13.5 a connecting animation. **The bundle to upload first is 0.17.6's**
(release run 52654901057, artifact `play-bundle`, kept until 2027-03-30; after that, make a new release to get a fresh bundle).
It has no trial or purchase: it's only for starting the tests. The first public release on Play needs a version with
the purchase (0.18.0 is the first), after trying it with a license tester ([The purchase](packaging/play/README.md#the-purchase)).

Waiting on the owner, in order:
1. Create the Play Console account (personal) and choose a dedicated public support email.
2. Back up the signing key folder; run PEPK (in the guide) so Play signs with the same key as GitHub releases.
3. Internal testing with the 0.17.6 bundle; then a **closed test with at least 12 testers opted in for 14
   days in a row** (required for personal accounts created after Nov 13, 2023; organization accounts with a
   D-U-N-S number are exempt). Testers should have Windows PCs so they can really use it.
4. An unlisted demo video for the reviewers; then apply for production.

When the app goes live: change the README FAQ "Why isn't the app on the Play Store?", add the Play link,
and move "Google Play" out of the roadmap.

Screenshots and art: see "Remaking the images" in the Play guide (`--test-image`, `--pc-name`, Android
demo mode, no alpha channel, long side at most twice the short side). Don't mention other apps or brands
in the Play listing.

## Testing without hardware (Android emulator)

- The emulator reaches the host on the same PC at **10.0.2.2** (discovery finds it too). Its connections
  arrive from 127.0.0.1, so the host treats them as USB and pairs without a code (the Wi-Fi pairing screen
  can't be shown this way).
- A tablet-like AVD: 2560×1600 at 320 dpi; a phone: 1080×2400 at 420 dpi. Make temporary AVDs for tests
  and delete them afterwards; don't modify AVDs the owner uses.
- Force landscape: `adb shell settings put system accelerometer_rotation 0` and `... user_rotation 1`.
- Debug and local builds use the committed debug key, so they can't install over a released app (and the
  other way round) without uninstalling.
- Don't let Play Protect upload test APKs to Google: choose "install without scanning".
- With the setup installed, quit the installed Splitframe (tray icon → *Quit Splitframe*) before running
  the host from source, or they compete for port 8790.

Hidden host options for tests and screenshots: `--test-pattern` (visible), `--test-image FILE` (streams a
still picture), `--pc-name NAME` (the name tablets see), `--clipboard-file FILE` (a text file instead of the
clipboard).

## Next work

1. **Test on real hardware**: the top item in the README's roadmap, and now possible on this Windows PC. CI
   has no screen, so these were never tried for real:
   - the setup installing the Virtual Display Driver and the virtual monitor appearing;
   - the setup's screens; installing the app by QR code (it now leads to the GitHub release over HTTPS);
   - the *Update available* button over Wi-Fi (checked download, PackageInstaller);
   - Wi-Fi pairing with the 6-digit code; pen pressure/tilt; sound; the shared clipboard both ways;
   - automatic quality and frame rate on a real network; portrait and auto-rotate.
   Fix what breaks, add a changelog bullet for each fix.
2. Google Play steps above (mostly the owner's), then fixes from testers.
3. Roadmap *Later*: more sound formats, new resolutions without a driver restart, zero-copy encoding by default.

Other things only the owner can do: sign the winget CLA, upload `docs/images/social-preview.png` as the
repository's social preview (GitHub settings), check the "Splitframe" name for trademarks, apply to SignPath.
