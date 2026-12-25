// Draws Resources/AppIcon.icns: the installer icon of the Windows app on the macOS icon grid.
// Run: swift scripts/make-icon.swift
import AppKit

func color(_ hex: Int) -> CGColor {
    CGColor(srgbRed: Double(hex >> 16 & 255) / 255, green: Double(hex >> 8 & 255) / 255, blue: Double(hex & 255) / 255, alpha: 1)
}

func gradient(_ context: CGContext, _ path: CGPath, _ top: Int, _ bottom: Int) {
    context.saveGState()
    context.addPath(path)
    context.clip()
    let box = path.boundingBox
    let colors = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB), colors: [color(top), color(bottom)] as CFArray, locations: nil)!
    context.drawLinearGradient(colors, start: CGPoint(x: 0, y: box.minY), end: CGPoint(x: 0, y: box.maxY), options: [])
    context.restoreGState()
}

func draw(_ pixels: Int) -> Data {
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8, samplesPerPixel: 4,
                                  hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    let context = NSGraphicsContext(bitmapImageRep: bitmap)!.cgContext
    let scale = Double(pixels) / 1024
    context.translateBy(x: 0, y: Double(pixels))
    context.scaleBy(x: scale, y: -scale)
    let card = CGPath(roundedRect: CGRect(x: 100, y: 100, width: 824, height: 824), cornerWidth: 185, cornerHeight: 185, transform: nil)
    context.saveGState()
    context.setShadow(offset: CGSize(width: 0, height: -10 * scale), blur: 20 * scale, color: CGColor(gray: 0, alpha: 0.3))
    context.addPath(card)
    context.setFillColor(color(0xFFFFFF))
    context.fillPath()
    context.restoreGState()
    gradient(context, card, 0xFFFFFF, 0xE9ECF3)

    // The rest uses the 256-point grid of the Windows icon.
    context.translateBy(x: 100, y: 100)
    context.scaleBy(x: 824.0 / 256, y: 824.0 / 256)
    let lid = CGMutablePath()
    lid.addLines(between: [CGPoint(x: 84, y: 62), CGPoint(x: 172, y: 62), CGPoint(x: 199, y: 104), CGPoint(x: 57, y: 104)])
    lid.closeSubpath()
    context.addPath(lid)
    context.setFillColor(color(0xFCDFAE))
    context.fillPath()
    let body = CGPath(roundedRect: CGRect(x: 56, y: 98, width: 144, height: 104), cornerWidth: 22, cornerHeight: 22, transform: nil)
    gradient(context, body, 0xF2BC6B, 0xC98031)
    context.setFillColor(color(0x22C55E))
    context.fillEllipse(in: CGRect(x: 136, y: 136, width: 84, height: 84))
    context.setStrokeColor(color(0xFFFFFF))
    context.setLineWidth(10)
    context.setLineCap(.round)
    context.setLineJoin(.round)
    context.addLines(between: [CGPoint(x: 178, y: 158), CGPoint(x: 178, y: 194)])
    context.strokePath()
    context.addLines(between: [CGPoint(x: 162, y: 180), CGPoint(x: 178, y: 195), CGPoint(x: 194, y: 180)])
    context.strokePath()
    return bitmap.representation(using: .png, properties: [:])!
}

let set = FileManager.default.temporaryDirectory.appending(path: "AppIcon.iconset")
try? FileManager.default.removeItem(at: set)
try FileManager.default.createDirectory(at: set, withIntermediateDirectories: true)
for size in [16, 32, 128, 256, 512] {
    try draw(size).write(to: set.appending(path: "icon_\(size)x\(size).png"))
    try draw(size * 2).write(to: set.appending(path: "icon_\(size)x\(size)@2x.png"))
}
let pack = try Process.run(URL(fileURLWithPath: "/usr/bin/iconutil"),
                           arguments: ["-c", "icns", set.path, "-o", "Resources/AppIcon.icns"])
pack.waitUntilExit()
exit(pack.terminationStatus)
