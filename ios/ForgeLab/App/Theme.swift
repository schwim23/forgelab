import SwiftUI

/// Kettle Ember: a dark room, one warm colour. The Workout screen is read from the floor, so it's all
/// big type and strong contrast.
extension Color {
    static let ember = Color(red: 1.0, green: 0.42, blue: 0.17)  // #FF6B2B
    static let coal = Color(red: 0.07, green: 0.07, blue: 0.08)
    static let ash = Color(white: 0.62)

    /// The pace zone's colour on a run.
    static func zone(_ name: String?) -> Color {
        switch name {
        case "walk": Color(white: 0.7)
        case "easy": .green
        case "moderate": .yellow
        case "hard": .orange
        case "sprint": .red
        default: .ember
        }
    }
}

extension Color {
    /// A heart-rate zone's colour (1 to 5).
    static func heartZone(_ zone: Int?) -> Color {
        switch zone {
        case 1: Color(white: 0.7)
        case 2: .green
        case 3: .yellow
        case 4: .orange
        case 5: .red
        default: .white
        }
    }
}

/// The big button at the bottom of a screen.
struct Primary: ButtonStyle {
    var color: Color = .ember
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.title3.bold())
            .frame(maxWidth: .infinity, minHeight: 56)
            .foregroundStyle(.black)
            .background(color.opacity(configuration.isPressed ? 0.7 : 1), in: .rect(cornerRadius: 16))
    }
}

/// A one-line error under whatever failed.
struct Problem: View {
    let text: String?
    var body: some View {
        if let text {
            Label(text, systemImage: "exclamationmark.triangle.fill")
                .font(.callout).foregroundStyle(.orange)
        }
    }
}

extension String {
    /// "upper" as the app says it.
    var focusName: String {
        switch self {
        case "upper": "Upper"
        case "lower": "Lower"
        case "full": "Full body"
        case "core": "Core and conditioning"
        case "quick": "Quick 10"
        case "stretch": "Stretch 5"
        default: capitalized
        }
    }

    var partName: String {
        switch self {
        case "warmup": "Warm-up"
        case "strength": "Strength"
        case "circuit": "Circuit"
        case "bursts": "Bursts"
        case "stretch": "Stretch"
        case "finisher": "Finisher"
        case "cooldown": "Cool-down"
        default: capitalized
        }
    }
}

/// 245 seconds as "4:05".
func clock(_ seconds: Double) -> String {
    let s = Int(seconds.rounded(.up))
    return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
}

/// 7.5 as "7.5", 50 as "50", 52.5 as "52.5".
func number(_ value: Double) -> String {
    value.rounded() == value ? String(Int(value)) : String(format: "%.1f", value)
}

/// 0.058 as "0.06", 0.25 as "0.25", 0.5 as "0.5", 2 as "2".
func miles(_ value: Double) -> String {
    var text = String(format: "%.2f", value)
    while text.hasSuffix("0") { text.removeLast() }
    if text.hasSuffix(".") { text.removeLast() }
    return text
}

/// A treadmill speed, always with its tenth: "6.0".
func mph(_ value: Double) -> String { String(format: "%.1f", value) }
