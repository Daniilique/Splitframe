import AppKit
for skip in [false, true] { for p in [0.1, 0.25, 0.7503] {
    let e = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: .zero, mouseButton: .left)!
    e.setIntegerValueField(.mouseEventSubtype, value: 1)
    if !skip { e.setDoubleValueField(.mouseEventPressure, value: p) }
    e.setIntegerValueField(.tabletEventDeviceID, value: 1)
    e.setDoubleValueField(.tabletEventPointPressure, value: p)
    print("LEVELS without mouse pressure:", skip, "set", p, "NSEvent", NSEvent(cgEvent: e)!.pressure, "mouse", e.getDoubleValueField(.mouseEventPressure), "tablet", e.getDoubleValueField(.tabletEventPointPressure))
} }
