// Draws the Atelier icon into an .iconset folder: an ink serif "A" on white paper, with a
// hairline rule (the site's palette: ink #2b2b2b, rule #e3e0da, faint #b9b6b0; no blue).
// Usage: makeicon <output.iconset>

import AppKit

func rgb(_ hex: Int) -> NSColor {
    NSColor(srgbRed: CGFloat((hex >> 16) & 0xff) / 255, green: CGFloat((hex >> 8) & 0xff) / 255,
            blue: CGFloat(hex & 0xff) / 255, alpha: 1)
}

func render(pixels: Int) -> Data {
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
        samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0)!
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

    // Monogram: a serif capital A in ink, optically centred above a short rule.
    let base = NSFont.systemFont(ofSize: 560 * s, weight: .regular)
    let font = base.fontDescriptor.withDesign(.serif).flatMap { NSFont(descriptor: $0, size: 560 * s) }
        ?? NSFont(name: "Georgia", size: 560 * s) ?? base
    let attrs: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: rgb(0x2b2b2b)]
    let glyph = NSAttributedString(string: "A", attributes: attrs)
    // draw(at:) takes the line's lower-left corner, which sits `descender` below the baseline.
    let baseline = 548 * s - font.capHeight / 2
    glyph.draw(at: NSPoint(x: 512 * s - glyph.size().width / 2, y: baseline + font.descender))

    // The rule under the monogram, the site's "faint" decoration colour.
    rgb(0xb9b6b0).setFill()
    NSRect(x: 392 * s, y: 268 * s, width: 240 * s, height: max(1, 8 * s)).fill()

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
