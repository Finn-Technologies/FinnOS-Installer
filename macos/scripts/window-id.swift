// Prints the window number of a process once its window is on screen.
import CoreGraphics
import Foundation

let owner = Int(CommandLine.arguments[1])!
for _ in 0..<60 {
    let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] ?? []
    if let window = windows.first(where: {
        $0[kCGWindowOwnerPID as String] as? Int == owner && $0[kCGWindowLayer as String] as? Int == 0
    }) {
        print(window[kCGWindowNumber as String] as! Int)
        exit(0)
    }
    usleep(250_000)
}
exit(1)
