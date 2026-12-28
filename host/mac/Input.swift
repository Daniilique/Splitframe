// Touch, pen and keyboard from the tablet. splitframe_mac.py sends them to stdin while streaming, one a line:
//   move X Y      where the finger is, 0 to 65535 across the monitor and down
//   button N D    N: 0 left, 1 right, 2 middle; D: 1 down, 0 up
//   wheel V H     120 is one notch of a mouse wheel; up and right are positive
//   key CODE D    a Mac key code
//   text CODE     types the character with this Unicode number, whatever the keyboard layout
//   release       lets go of everything that's held

import AppKit
import CoreGraphics

/// Used on one thread only: the one that reads stdin.
final class Input {
    private let displayID: CGDirectDisplayID
    private let source = CGEventSource(stateID: .hidSystemState)
    private var allowed = CGPreflightPostEventAccess()
    private var checkedAt = Date()
    private var position: CGPoint?
    private var buttonsDown: Set<Int> = []
    private var keysDown: Set<CGKeyCode> = []
    private var scrollRest = (vertical: 0.0, horizontal: 0.0)  // less than a pixel
    private var lastClick = (button: -1, at: Date.distantPast, position: CGPoint.zero, count: Int64(0))

    private static let modifiers: [CGKeyCode: CGEventFlags] = [
        54: .maskCommand, 55: .maskCommand, 56: .maskShift, 60: .maskShift,
        58: .maskAlternate, 61: .maskAlternate, 59: .maskControl, 62: .maskControl,
    ]
    private static let allModifiers: CGEventFlags = [.maskCommand, .maskShift, .maskAlternate, .maskControl]
    private static let pointsPerNotch = 48.0

    init(displayID: CGDirectDisplayID) {
        self.displayID = displayID
        source?.localEventsSuppressionInterval = 0  // or the Mac's own mouse stops for a moment after each event
    }

    /// Says what to do if macOS doesn't allow it yet. The picture works without.
    static func askForPermission() {
        guard !CGPreflightPostEventAccess(), !CGRequestPostEventAccess() else { return }
        note("touch and keyboard aren't allowed yet. Open System Settings > Privacy & Security > Accessibility, "
             + "turn on the program you ran this from (usually Terminal), quit and reopen it, and try again")
    }

    func handle(_ line: String) {
        let words = line.split(separator: " ")
        let numbers = words.dropFirst().compactMap { Int($0) }
        if !allowed {  // it can be allowed while this runs
            guard Date().timeIntervalSince(checkedAt) > 2 else { return }
            checkedAt = Date()
            allowed = CGPreflightPostEventAccess()
            guard allowed else { return }
        }
        switch (words.first ?? "", numbers.count) {
        case ("move", 2): move(numbers[0], numbers[1])
        case ("button", 2): button(numbers[0], down: numbers[1] != 0)
        case ("wheel", 2): wheel(numbers[0], numbers[1])
        case ("key", 2): if let code = CGKeyCode(exactly: numbers[0]) { key(code, down: numbers[1] != 0) }
        case ("text", 1): if let c = UInt32(exactly: numbers[0]).flatMap(Unicode.Scalar.init) { type(c) }
        case ("release", 0): releaseAll()
        default: break
        }
    }

    func releaseAll() {
        for button in buttonsDown { self.button(button, down: false) }
        for code in keysDown { key(code, down: false) }
    }

    private var flags: CGEventFlags {
        keysDown.reduce(into: CGEventFlags()) { $0.formUnion(Input.modifiers[$1] ?? []) }
    }

    /// Keeps what macOS set itself, such as that a key is on the number pad.
    private func post(_ event: CGEvent?, flags: CGEventFlags) {
        guard let event = event else { return }
        event.flags = event.flags.subtracting(Input.allModifiers).union(flags)
        event.post(tap: .cghidEventTap)
    }

    // MARK: Mouse

    private func move(_ x: Int, _ y: Int) {
        let area = CGDisplayBounds(displayID)  // asked each time: monitors can be rearranged
        let to = CGPoint(x: area.minX + Double(x) / 65535 * (area.width - 1),
                         y: area.minY + Double(y) / 65535 * (area.height - 1))
        position = to
        let (type, button): (CGEventType, CGMouseButton) =
            buttonsDown.contains(0) ? (.leftMouseDragged, .left)
            : buttonsDown.contains(1) ? (.rightMouseDragged, .right)
            : buttonsDown.contains(2) ? (.otherMouseDragged, .center) : (.mouseMoved, .left)
        post(CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: to, mouseButton: button),
             flags: flags)
    }

    private func button(_ number: Int, down: Bool) {
        let kinds: [(CGEventType, CGEventType, CGMouseButton)] = [
            (.leftMouseDown, .leftMouseUp, .left), (.rightMouseDown, .rightMouseUp, .right),
            (.otherMouseDown, .otherMouseUp, .center),
        ]
        guard kinds.indices.contains(number), down != buttonsDown.contains(number) else { return }
        let at = position ?? CGEvent(source: nil)?.location ?? .zero
        if down {
            // macOS wants to be told that a click is the second of a double-click.
            let again = lastClick.button == number && Date().timeIntervalSince(lastClick.at) < NSEvent.doubleClickInterval
                && abs(lastClick.position.x - at.x) < 12 && abs(lastClick.position.y - at.y) < 12  // (a finger)
            lastClick = (number, Date(), at, again ? lastClick.count + 1 : 1)
            buttonsDown.insert(number)
        } else {
            buttonsDown.remove(number)
        }
        let (downType, upType, button) = kinds[number]
        let event = CGEvent(mouseEventSource: source, mouseType: down ? downType : upType, mouseCursorPosition: at,
                            mouseButton: button)
        event?.setIntegerValueField(.mouseEventClickState, value: lastClick.count)
        post(event, flags: flags)
    }

    private func wheel(_ vertical: Int, _ horizontal: Int) {
        scrollRest.vertical += Double(vertical) / 120 * Input.pointsPerNotch
        scrollRest.horizontal -= Double(horizontal) / 120 * Input.pointsPerNotch  // (left is positive on a Mac)
        let v = scrollRest.vertical.rounded(.towardZero), h = scrollRest.horizontal.rounded(.towardZero)
        guard v != 0 || h != 0 else { return }
        scrollRest.vertical -= v
        scrollRest.horizontal -= h
        post(CGEvent(scrollWheelEvent2Source: source, units: .pixel, wheelCount: 2, wheel1: Int32(v), wheel2: Int32(h),
                     wheel3: 0), flags: flags)
    }

    // MARK: Keyboard

    private func key(_ code: CGKeyCode, down: Bool) {
        let held = keysDown.contains(code)
        if down { keysDown.insert(code) } else { keysDown.remove(code) }
        guard down || held else { return }
        let event = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: down)
        if down && held { event?.setIntegerValueField(.keyboardEventAutorepeat, value: 1) }
        post(event, flags: flags)
    }

    private func type(_ character: Unicode.Scalar) {
        let units = Array(String(character).utf16)
        for down in [true, false] {
            let event = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: down)
            event?.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
            post(event, flags: [])
        }
    }
}
