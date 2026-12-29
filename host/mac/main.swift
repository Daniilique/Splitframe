// Splitframe's helper for the Mac. See README.md in this folder.

import AppKit

let usage = """
    Usage: splitframe-mac test|check|stream|clipboard|move|events [options]
      test    adds a virtual monitor, captures it for a few seconds and says what worked
      check   says whether this Mac can do it, and asks for the permission to record the screen
      stream  writes the monitor's pictures to stdout, for Splitframe's host
      clipboard  reads and sets the copied text, for Splitframe's host
      move    shows a moving bar on the monitor that a running stream added
      events  shows a window there that prints the clicks and keys it gets
    Options: [--width 2560] [--height 1600] [--fps 60] [--hidpi] [--seconds 10] [--no-mouse] [--input] [--sound-to N]
      --hidpi     a sharp (Retina) monitor: the same pixels, with text and windows twice as large
      --seconds   how long (test, move, events)
      --no-mouse  leaves the mouse pointer out of the picture
      --input     takes touches and keys on stdin (stream), or asks for the permission to (check)
      --sound-to  writes the Mac's sound to this open file descriptor (stream)
    """

struct Options {
    var width = 2560, height = 1600, fps = 60, seconds = 10
    var hiDPI = false, showMouse = true, input = false
    var soundTo: Int?

    init(_ arguments: ArraySlice<String>) throws {
        var rest = arguments
        func number(_ name: String, _ range: ClosedRange<Int>) throws -> Int {
            guard let text = rest.popFirst(), let value = Int(text), range.contains(value) else {
                throw Failure(message: "\(name) needs a number from \(range.lowerBound) to \(range.upperBound).", code: 2)
            }
            return value
        }
        while let argument = rest.popFirst() {
            switch argument {
            case "--width": width = try number(argument, 320...7680) & ~1
            case "--height": height = try number(argument, 320...7680) & ~1
            case "--fps": fps = try number(argument, 10...120)
            case "--seconds": seconds = try number(argument, 2...600)
            case "--hidpi": hiDPI = true
            case "--no-mouse": showMouse = false
            case "--input": input = true
            case "--sound-to": soundTo = try number(argument, 3...65535)
            default: throw Failure(message: "Unknown option: \(argument)\n\(usage)", code: 2)
            }
        }
    }
}

/// To stderr: `stream` has its pictures on stdout.
func note(_ text: String) {
    FileHandle.standardError.write(Data((text + "\n").utf8))
}

/// What macOS lists in its privacy settings: the program that started this one.
let programToAllow = CommandLine.arguments[0].contains(".app/Contents/")
    ? "Splitframe" : "the program you ran this from (usually Terminal)"

func quit(_ why: String, _ code: Int32) -> Never {
    note(why)
    exit(code)
}

var streaming: Streaming?
var openedApp: App?  // (NSApplication doesn't keep its delegate)

setvbuf(stdout, nil, _IOLBF, 0)
let command = CommandLine.arguments.dropFirst().first ?? ""
if command.isEmpty || command.hasPrefix("-psn"), let host = bundledHost() {  // opened as an app
    signal(SIGPIPE, SIG_IGN)
    MainActor.assumeIsolated {
        openedApp = App(hostFolder: host)
        NSApplication.shared.delegate = openedApp
        NSApplication.shared.setActivationPolicy(.accessory)
        NSApplication.shared.run()
    }
    exit(0)
}
if ["-h", "--help", "help"].contains(command) {
    print(usage)
    exit(0)
}
if command == "clipboard" {
    signal(SIGPIPE, SIG_DFL)  // ends with the host
    serveClipboard()
    exit(0)
}
guard ["test", "check", "stream", "move", "events"].contains(command) else { quit(usage, 2) }
do {
    let options = try Options(CommandLine.arguments.dropFirst(2))
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)  // no Dock icon
    Task { @MainActor in
        do {
            switch command {
            case "test":
                try await runTest(options)
                exit(0)
            case "move":
                try await runMove(options)
                exit(0)
            case "events":
                try await runEvents(options)
                exit(0)
            case "check":
                try checkVirtualMonitors()
                if options.input { Input.askForPermission() }
                try checkCapturePermission()
                exit(0)
            default:
                streaming = try await startStream(options)
            }
        } catch let failure as Failure {
            quit((command == "test" ? "FAILED: " : "") + failure.message, failure.code)
        } catch {
            quit((command == "test" ? "FAILED: " : "") + error.localizedDescription, 1)
        }
    }
    app.run()
} catch let failure as Failure {
    quit(failure.message, failure.code)
}
