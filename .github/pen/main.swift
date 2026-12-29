// Temporary: the helper's pen on the main screen, driven from stdin.
import AppKit
func note(_ text: String) { FileHandle.standardError.write(Data((text + "\n").utf8)) }
let programToAllow = "this"
print("may post events:", CGPreflightPostEventAccess())
let input = Input(displayID: CGMainDisplayID())
while let line = readLine() { input.handle(line) }
input.releaseAll()
usleep(300_000)
