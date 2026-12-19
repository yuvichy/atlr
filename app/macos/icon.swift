// Draws the atlr icon into an .iconset folder: "atlr" in SF Mono medium, in the site's ink
// #2b2b2b (never pure black) on a white rounded tile with the site's hairline rule #e3e0da as
// its edge, like the page itself.
// The word is fitted to 600 px of the 1024 grid and optically centred on its measured ink.
// At 32 px and below it is a single heavy "a" instead, which still reads at that size.
// Usage: makeicon <output.iconset>

import AppKit

func rgb(_ hex: Int) -> NSColor {
    NSColor(srgbRed: CGFloat((hex >> 16) & 0xff) / 255, green: CGFloat((hex >> 8) & 0xff) / 255,
            blue: CGFloat(hex & 0xff) / 255, alpha: 1)
}

func bitmap(_ pixels: Int) -> NSBitmapImageRep {
    NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
        samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0)!
}

/// The real ink bounds of `str`, relative to its draw point: drawn into a scratch bitmap and
/// scanned, because font metrics (ascender, descender, side bearings) are not where the ink is.
func inkBounds(_ str: NSAttributedString, px: Int) -> NSRect {
    let rep = bitmap(px)
    let q = CGFloat(px) / 4
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    str.draw(at: NSPoint(x: q, y: q))
    NSGraphicsContext.restoreGraphicsState()
    var minX = px, maxX = 0, minY = px, maxY = 0
    for y in 0..<px {
        for x in 0..<px where (rep.colorAt(x: x, y: y)?.alphaComponent ?? 0) > 0.3 {
            minX = min(minX, x); maxX = max(maxX, x)
            minY = min(minY, y); maxY = max(maxY, y)
        }
    }
    // Bitmap rows run top-down; drawing coordinates run bottom-up.
    return NSRect(x: CGFloat(minX) - q, y: CGFloat(px - 1 - maxY) - q,
                  width: CGFloat(maxX - minX + 1), height: CGFloat(maxY - minY + 1))
}

func render(pixels: Int) -> Data {
    let rep = bitmap(pixels)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = CGFloat(pixels) / 1024  // drawn on the 1024 macOS icon grid

    // Paper tile: 824 x 824 with the system corner radius, a soft shadow and a hairline edge.
    let tile = NSRect(x: 100 * s, y: 100 * s, width: 824 * s, height: 824 * s)
    let path = NSBezierPath(roundedRect: tile, xRadius: 185 * s, yRadius: 185 * s)
    NSGraphicsContext.saveGraphicsState()
    let shadow = NSShadow()
    shadow.shadowColor = NSColor(white: 0, alpha: 0.22)
    shadow.shadowBlurRadius = 18 * s
    shadow.shadowOffset = NSSize(width: 0, height: -8 * s)
    shadow.set()
    NSColor.white.setFill()
    path.fill()
    NSGraphicsContext.restoreGraphicsState()
    rgb(0xe3e0da).setStroke()
    path.lineWidth = max(1, 3 * s)
    path.stroke()

    // The word, shrunk until it fits 600 px of the grid. At 32 px and below the four letters
    // blur to grey, so the icon is one heavy "a", larger, in the same ink.
    let small = pixels <= 32
    var size: CGFloat = (small ? 1200 : 400) * s
    var str: NSAttributedString
    repeat {
        let font = NSFont.monospacedSystemFont(ofSize: size, weight: small ? .heavy : .medium)
        str = NSAttributedString(string: small ? "a" : "atlr", attributes: [
            .font: font, .foregroundColor: rgb(0x2b2b2b), .kern: -4 * s,
        ])
        size -= 4 * s
    } while str.size().width > (small ? 640 * s : 600 * s)

    // Optical centre: the measured ink, not the line box, sits in the middle of the tile.
    let ink = inkBounds(str, px: pixels)
    let inkBottom = 512 * s - ink.height / 2
    str.draw(at: NSPoint(x: 512 * s - ink.width / 2 - ink.minX, y: inkBottom - ink.minY))

    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

let args = CommandLine.arguments
guard args.count == 2 else {
    FileHandle.standardError.write("usage: makeicon <output.iconset>\n".data(using: .utf8)!)
    exit(2)
}
let out = URL(fileURLWithPath: args[1])
try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let name = scale == 1 ? "icon_\(points)x\(points).png" : "icon_\(points)x\(points)@2x.png"
        try render(pixels: points * scale).write(to: out.appendingPathComponent(name))
    }
}
