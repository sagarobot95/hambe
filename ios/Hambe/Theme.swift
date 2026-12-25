import SwiftUI
import UIKit

/// The colours of Hambe's icon.
enum Theme {
    static let orange = Color(red: 0xFD / 255, green: 0x6A / 255, blue: 0x2E / 255)
    static let gradient = LinearGradient(colors: [Color(red: 0xFD / 255, green: 0x80 / 255, blue: 0x36 / 255), Color(red: 0xFD / 255, green: 0x4F / 255, blue: 0x2A / 255)],
                                         startPoint: .topLeading, endPoint: .bottomTrailing)
    static let black = Color(red: 0x07 / 255, green: 0x09 / 255, blue: 0x08 / 255)
    static let accent = dynamic(0xD93D0C, 0xFD8036)
    static let background = dynamic(0xFFFAF6, 0x120C09)
    static let card = dynamic(0xFFEEE3, 0x24170F)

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

struct OrangeButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.headline).foregroundStyle(Theme.black).frame(maxWidth: .infinity).padding(.vertical, 14)
            .background(Theme.gradient, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.4)
    }
}
