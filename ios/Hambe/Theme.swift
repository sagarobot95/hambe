import SwiftUI
import UIKit

/// The colours of Hambe's icon.
enum Theme {
    static let yellow = rgb(0xFFD302)
    static let rust = rgb(0xA93D1B)
    static let gradient = LinearGradient(colors: [rgb(0xFFDC2E), rgb(0xFFC400)], startPoint: .topLeading, endPoint: .bottomTrailing)
    /// Text on yellow.
    static let ink = rgb(0x1C0B04)
    /// Text and small marks: yellow can't be read on a light page.
    static let accent = dynamic(0xA93D1B, 0xFFD302)
    static let background = dynamic(0xFFFCF0, 0x160C07)
    static let card = dynamic(0xFFF3C4, 0x2C1A0F)

    private static func rgb(_ v: UInt32) -> Color {
        Color(red: Double(v >> 16 & 255) / 255, green: Double(v >> 8 & 255) / 255, blue: Double(v & 255) / 255)
    }

    private static func dynamic(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(UIColor { t in
            let v = t.userInterfaceStyle == .dark ? dark : light
            return UIColor(red: CGFloat(v >> 16 & 255) / 255, green: CGFloat(v >> 8 & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1)
        })
    }
}

/// Your own picture when it was put in after the build (tools/personalise.py), else the H.
struct HambeIcon: View {
    let size: CGFloat
    private static let picture = Bundle.main.path(forResource: "HambeIcon", ofType: "png").flatMap(UIImage.init(contentsOfFile:))

    var body: some View {
        Group {
            if let p = Self.picture { Image(uiImage: p).resizable() } else { Theme.gradient }
        }
        .frame(width: size, height: size)
        .clipShape(RoundedRectangle(cornerRadius: size * 0.23, style: .continuous))
        .accessibilityHidden(true)
    }
}

struct YellowButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.headline).foregroundStyle(Theme.ink).frame(maxWidth: .infinity).padding(.vertical, 14)
            .background(Theme.gradient, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.4)
    }
}
