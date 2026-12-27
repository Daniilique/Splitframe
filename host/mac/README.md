# Mac support: the first test

Splitframe can't run on a Mac yet. This small program finds out whether it could. It adds a virtual monitor, shows a moving white bar on it, captures the picture and the Mac's sound for 10 seconds, prints the results, and removes the monitor.

It saves nothing and sends nothing. The way it adds a monitor isn't documented by Apple, so it may not work on every macOS version.

You need macOS 13 or newer.

1. Install Apple's command line tools, if you don't have them: `xcode-select --install`
2. Get this branch and build the test:

   ```
   git clone -b mac-support https://github.com/Daniilique/Splitframe.git
   cd Splitframe
   sh host/mac/build.sh
   ```
3. Run it in Terminal: `host/mac/out/splitframe-mac-test`
4. The first time, macOS asks whether Terminal may record the screen. Allow it in *System Settings → Privacy & Security*, quit and reopen Terminal, and run it again.

The screens may flicker for a moment when the monitor is added and removed. If the last line starts with `PASSED`, the hard part works on that Mac.

Options: `--width`, `--height`, `--fps`, `--seconds`, and `--hidpi` for a sharp (Retina) monitor.
