import Foundation
import Security

/// The session token lives in the Keychain, on this device only. It's never in the repo or a log.
enum Keychain {
    private static let account = "session"
    /// Where it was kept until Apple was the only way to sign in.
    static let oldAccount = "device-token"

    static var token: String? { read(account) ?? moved() }

    static func save(_ token: String) {
        delete(oldAccount)
        delete(account)
        if !token.isEmpty { _ = add(token, account) }
    }

    /// An updated app stays signed in: a session in the old place is moved. Anything else there is a token
    /// made by hand on the server, which no longer works, so it's deleted.
    private static func moved() -> String? {
        guard let old = read(oldAccount) else { return nil }
        guard old.hasPrefix("flabs_") else { delete(oldAccount); return nil }
        if add(old, account) { delete(oldAccount) }
        return old
    }

    private static func query(_ account: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "com.schwim23.forgelab",
         kSecAttrAccount as String: account]
    }

    private static func read(_ account: String) -> String? {
        var item: CFTypeRef?
        let ask = query(account).merging([kSecReturnData as String: true]) { $1 }
        guard SecItemCopyMatching(ask as CFDictionary, &item) == errSecSuccess, let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    static func add(_ token: String, _ account: String) -> Bool {
        let item = query(account).merging([
            kSecValueData as String: Data(token.utf8),
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]) { $1 }
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }

    private static func delete(_ account: String) { SecItemDelete(query(account) as CFDictionary) }
}
