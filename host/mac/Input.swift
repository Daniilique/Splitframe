// Touch, pen and keyboard from the tablet. splitframe_mac.py sends them to stdin while streaming, one a line:
//   move X Y      where the finger is, 0 to 65535 across the monitor and down
//   button N D    N: 0 left, 1 right, 2 middle; D: 1 down, 0 up
//   pen X Y P TX TY F  the pen: pressure 0 to 65535; tilt in degrees, right and towards the user positive;
//                 F adds up 1 touching, 2 side button, 4 eraser end, 8 near the screen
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
    private var pen: PenSample?  // set while its events are made
    private var penNear: Int64?  // which end of the pen is near the screen (NSEvent.PointingDeviceType)
    private var penButton: Int?  // the mouse button it holds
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
             + "turn on \(programToAllow), quit and reopen it, and try again")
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
        case ("pen", 6): movePen(numbers)
        case ("wheel", 2): wheel(numbers[0], numbers[1])
        case ("key", 2): if let code = CGKeyCode(exactly: numbers[0]) { key(code, down: numbers[1] != 0) }
        case ("text", 1): if let c = UInt32(exactly: numbers[0]).flatMap(Unicode.Scalar.init) { type(c) }
        case ("release", 0): releaseAll()
        default: break
        }
    }

    func releaseAll() {
        penButton = nil
        for button in buttonsDown { self.button(button, down: false) }
        for code in keysDown { key(code, down: false) }
        penLeaves()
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

    private func point(_ x: Int, _ y: Int) -> CGPoint {
        let area = CGDisplayBounds(displayID)  // asked each time: monitors can be rearranged
        return CGPoint(x: area.minX + Double(x) / 65535 * (area.width - 1),
                       y: area.minY + Double(y) / 65535 * (area.height - 1))
    }

    private func move(_ x: Int, _ y: Int) {
        let to = point(x, y)
        position = to
        let (type, button): (CGEventType, CGMouseButton) =
            buttonsDown.contains(0) ? (.leftMouseDragged, .left)
            : buttonsDown.contains(1) ? (.rightMouseDragged, .right)
            : buttonsDown.contains(2) ? (.otherMouseDragged, .center) : (.mouseMoved, .left)
        let event = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: to, mouseButton: button)
        pen?.describe(event)
        post(event, flags: flags)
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
        pen?.describe(event)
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

    // MARK: Pen

    /// As a drawing tablet's driver does it: "a pen is near", then mouse events that carry its pressure and tilt.
    private func movePen(_ n: [Int]) {
        let touching = n[5] & 1 != 0, sideButton = n[5] & 2 != 0, near = n[5] & 8 != 0 || touching
        let end = Int64((n[5] & 4 != 0 ? NSEvent.PointingDeviceType.eraser : .pen).rawValue)
        var sample = PenSample(x: n[0], y: n[1], pressure: touching ? Double(n[2]) / 65535 : 0, tiltX: n[3],
                               tiltY: n[4], buttons: (touching ? 1 : 0) | (sideButton ? 2 : 0))
        pen = sample
        defer { pen = nil }
        if let held = penButton, !touching {
            position = point(n[0], n[1])
            button(held, down: false)
            penButton = nil
        } else if penButton != nil {
            move(n[0], n[1])
        } else if near {
            if penNear != nil && penNear != end { penLeaves() }
            // Again before each stroke: a program that was opened or clicked since hasn't heard of the pen yet,
            // and programs ignore the pressure of a pen they don't know.
            if penNear == nil || touching { announce(end, near: true) }
            penNear = end
            sample.pressure = 0  // it isn't touching until the button below
            sample.buttons &= ~1
            swap(&sample, &pen!)
            move(n[0], n[1])
            pen = sample
            if touching {
                penButton = sideButton ? 1 : 0  // side button and touch: a right click
                button(penButton!, down: true)
            }
        }
        if !near { penLeaves() }
    }

    private func penLeaves() {
        if let end = penNear { announce(end, near: false) }
        penNear = nil
    }

    private func announce(_ end: Int64, near: Bool) {
        guard let event = CGEvent(source: source) else { return }
        event.type = .tabletProximity
        event.location = position ?? CGEvent(source: nil)?.location ?? .zero
        for (field, value) in [
            (.tabletProximityEventDeviceID, PenSample.device), (.tabletProximityEventPointerID, end),
            (.tabletProximityEventSystemTabletID, 1), (.tabletProximityEventTabletID, 1),
            (.tabletProximityEventVendorPointerType, 0x802),  // an ordinary pen (Qt looks at this)
            (.tabletProximityEventVendorUniqueID, 1), (.tabletProximityEventCapabilityMask, PenSample.capabilities),
            (.tabletProximityEventPointerType, end), (.tabletProximityEventEnterProximity, near ? 1 : 0),
        ] as [(CGEventField, Int64)] { event.setIntegerValueField(field, value: value) }
        post(event, flags: flags)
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

/// What the pen does at the moment of a mouse event.
private struct PenSample {
    let x: Int, y: Int
    var pressure: Double
    let tiltX: Int, tiltY: Int
    var buttons: Int64

    static let device: Int64 = 1
    /// NX_TABLET_CAPABILITY_...: device ID, x, y, buttons, tilt x, tilt y, pressure
    static let capabilities: Int64 = 0x1 | 0x2 | 0x4 | 0x40 | 0x80 | 0x100 | 0x400
    private static let fullTilt = 64.0  // degrees at 1.0, as Qt (Krita) counts it

    func describe(_ event: CGEvent?) {
        guard let event = event else { return }
        event.setIntegerValueField(.mouseEventSubtype, value: Int64(CGEventMouseSubtype.tabletPoint.rawValue))
        event.setDoubleValueField(.mouseEventPressure, value: pressure)  // (macOS keeps 256 levels of it)
        event.setIntegerValueField(.tabletEventDeviceID, value: PenSample.device)
        event.setIntegerValueField(.tabletEventPointX, value: Int64(x))
        event.setIntegerValueField(.tabletEventPointY, value: Int64(y))
        event.setIntegerValueField(.tabletEventPointButtons, value: buttons)
        event.setDoubleValueField(.tabletEventPointPressure, value: pressure)
        event.setDoubleValueField(.tabletEventTiltX, value: max(-1, min(1, Double(tiltX) / PenSample.fullTilt)))
        event.setDoubleValueField(.tabletEventTiltY, value: max(-1, min(1, Double(-tiltY) / PenSample.fullTilt)))
    }
}
