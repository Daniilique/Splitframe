# Mac support, from source

Most people want the app instead: see [Mac](../../README.md#mac-experimental) in the main README. This is for working on it.

A Mac can use the tablet as an extra monitor, with touch, pen, keyboard, sound and a shared clipboard. It has been tested on GitHub's Macs, with macOS 15 and 26, and tried on one real Mac with a tablet.

The way it adds a monitor isn't documented by Apple, so it may not work on every macOS version. You need macOS 13 or newer.

## Try it

1. Install Apple's command line tools, if you don't have them: `xcode-select --install`
2. Install FFmpeg, for example with [Homebrew](https://brew.sh): `brew install ffmpeg`
3. Get Splitframe and build the helper:

   ```
   git clone https://github.com/Daniilique/Splitframe.git
   cd Splitframe
   sh host/mac/build.sh
   ```
4. Start Splitframe in Terminal, and keep that window open:

   ```
   python3 host/splitframe_host.py -v
   ```
5. The first time, macOS asks whether Terminal may record the screen (for the picture and the sound) and control the Mac (*Accessibility*, for touch and keyboard). Allow both in *System Settings → Privacy & Security*, quit and reopen Terminal, and start it again. With `--no-input` it doesn't need the second one. If macOS asks about incoming connections or the local network, allow those too.
6. Open Splitframe on the tablet, on the same Wi-Fi, and tap the Mac. A new tablet has to be allowed on the Mac first: check that both show the same code.

To stop it, press Ctrl+C in Terminal. The extra monitor is there only while a tablet is connected.

## Touch, pen and keyboard

- Touch works as on Windows: tap to click, long press for a right click, two fingers to scroll.
- A pen works as a drawing tablet's pen, with pressure, tilt, side button (a right click) and eraser end, in programs that support those, such as Krita. With **Pen** set to **Mouse** in the app, it works as a mouse.
- **Win** on the key bar, or the Windows or Meta key on a keyboard, is **Command**. So copy is Win+C, not Ctrl+C. Alt is Option.
- Letters from the on-screen keyboard arrive as typed, in any alphabet. Caps Lock on a keyboard isn't passed on.

## Sound

What the Mac plays also plays on the tablet; it needs no extra permission or audio driver. It keeps playing on the Mac too, so turn the Mac's volume down if you only want it on the tablet. Turn it off in the app's Settings, or with `--no-audio`.

## Shared clipboard

Text copied on the Mac can be pasted on the tablet, and the other way round.
- Not shared: files, and what password managers mark as secret.
- Text from the tablet stays on this Mac. It isn't passed on to your other Apple devices.
- Newer macOS versions may ask whether Terminal may paste from other apps. Allow it, or only text from the tablet to the Mac works.
- Turn it off in the app's Settings, or with `--no-clipboard`.

## If it doesn't work

`host/mac/out/splitframe-mac test` tries only the monitor and its capture, for 10 seconds, without a tablet. If its last line starts with `PASSED`, that part works. It saves nothing and sends nothing.

## How it works

`splitframe-mac stream` (Swift) adds the monitor and writes its pictures to [splitframe_mac.py](../splitframe_mac.py), which passes them to FFmpeg. The touches and keys go the other way, to the helper's stdin ([Input.swift](Input.swift)), and the sound comes through a pipe of its own ([Sound.swift](Sound.swift)). A second helper reads and sets the clipboard ([Clipboard.swift](Clipboard.swift)). FFmpeg encodes the pictures on the Mac's graphics chip (`h264_videotoolbox`) if it can, or else on the processor. `python3 host/tests/screen_stream.py` tests all of it; it clicks and types on the extra monitor plays a tone and replaces what you copied, so don't use the Mac meanwhile.

**Splitframe.app** ([build-mac.sh](../installer/build-mac.sh)) has all of it inside. Its main program is the helper too, opened without a command: it shows the menu bar icon and runs the host ([App.swift](App.swift)). [mac_app.sh](../tests/mac_app.sh) tests it, and `screen_stream.py --app /Applications/Splitframe.app` streams with it.
