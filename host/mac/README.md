# Mac support: a first version

A Mac can stream its picture to the tablet, as an extra monitor. **Only the picture works so far:** no touch, keyboard, sound or clipboard yet. It has only been tried on GitHub's Macs with macOS 15, never with a real tablet.

The way it adds a monitor isn't documented by Apple, so it may not work on every macOS version. You need macOS 13 or newer.

## Try it

1. Install Apple's command line tools, if you don't have them: `xcode-select --install`
2. Install FFmpeg, for example with [Homebrew](https://brew.sh): `brew install ffmpeg`
3. Get this branch and build the helper:

   ```
   git clone -b mac-support https://github.com/Daniilique/Splitframe.git
   cd Splitframe
   sh host/mac/build.sh
   ```
4. Start Splitframe in Terminal, and keep that window open:

   ```
   python3 host/splitframe_host.py -v
   ```
5. The first time, macOS asks whether Terminal may record the screen. Allow it in *System Settings → Privacy & Security*, quit and reopen Terminal, and start it again. If macOS asks about incoming connections or the local network, allow those too.
6. Open Splitframe on the tablet, on the same Wi-Fi, and tap the Mac. A new tablet has to be allowed on the Mac first: check that both show the same code.

To stop it, press Ctrl+C in Terminal. The extra monitor is there only while a tablet is connected.

## If it doesn't work

`host/mac/out/splitframe-mac test` tries only the monitor and its capture, for 10 seconds, without a tablet. If its last line starts with `PASSED`, that part works. It saves nothing and sends nothing.

## How it works

`splitframe-mac stream` (Swift) adds the monitor and writes its pictures to [splitframe_mac.py](../splitframe_mac.py), which passes them to FFmpeg. FFmpeg encodes them on the Mac's graphics chip (`h264_videotoolbox`) if it can, or else on the processor. `python3 host/tests/screen_stream.py` tests all of it.
