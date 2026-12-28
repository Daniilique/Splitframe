// splitframe-mac clipboard: the Mac's clipboard as text, for splitframe_mac.py. It answers each line on stdin with
// one on stdout, until stdin closes:
//   count         a number that changes with every copy (macOS never asks the user about this one)
//   text          the copied text as a JSON string; null if there's none, or it isn't to be shared
//   set "TEXT"    copies this text (a JSON string); true or false

import AppKit

/// Not shared: what password managers mark as secret or only pass through (nspasteboard.org), and files, whose
/// "text" is just their name.
private let notShared: Set<NSPasteboard.PasteboardType> = [
    .init("org.nspasteboard.ConcealedType"), .init("org.nspasteboard.TransientType"), .fileURL,
]

func serveClipboard() {
    let board = NSPasteboard.general
    while let line = readLine() {
        autoreleasepool {
            var answer: Any = NSNull()
            if line == "count" {
                answer = board.changeCount
            } else if line == "text" {
                if notShared.isDisjoint(with: board.types ?? []), let text = board.string(forType: .string) {
                    answer = text
                }
            } else if line.hasPrefix("set "),
                      let text = try? JSONSerialization.jsonObject(with: Data(line.dropFirst(4).utf8),
                                                                   options: .fragmentsAllowed) as? String {
                // Only on this Mac: otherwise iCloud would pass it on to the user's other Apple devices.
                board.prepareForNewContents(with: .currentHostOnly)
                answer = board.setString(text, forType: .string)
            }
            let data = (try? JSONSerialization.data(withJSONObject: answer, options: .fragmentsAllowed)) ?? Data("null".utf8)
            FileHandle.standardOutput.write(data + Data("\n".utf8))
        }
    }
}
