import Foundation
import Security

struct Failure: Error {
    let message: String

    init(_ message: String) {
        self.message = message
    }
}

func baseQuery() -> [String: Any] {
    [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "rex-ai-commands.managed",
        kSecAttrAccount as String: "openai"
    ]
}

final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

func storedKey(_ query: [String: Any] = baseQuery()) throws -> Data {
    var q = query
    q[kSecReturnData as String] = true
    var result: CFTypeRef?
    let status = SecItemCopyMatching(q as CFDictionary, &result)
    guard status == errSecSuccess, let key = result as? Data else {
        throw Failure("Cannot read the managed Keychain item (\(status)). Unlock your login keychain or open Settings.")
    }
    return key
}

func request(_ key: Data, payload: [String: Any]? = nil) async throws -> Any {
    guard let secret = String(data: key, encoding: .utf8), !secret.isEmpty,
          secret.utf8.allSatisfy({ $0 >= 33 && $0 <= 126 }) else { throw Failure("Invalid key format.") }
    let endpoint = payload == nil ? "models" : "responses"
    var req = URLRequest(url: URL(string: "https://api.openai.com/v1/" + endpoint)!)
    req.setValue("Bearer " + secret, forHTTPHeaderField: "Authorization")
    if let payload = payload {
        let allowed: Set<String> = ["model", "instructions", "input", "max_output_tokens", "text", "store"]
        guard Set(payload.keys) == allowed, payload["store"] as? Bool == false,
              payload["input"] is String, payload["instructions"] is String,
              payload["max_output_tokens"] as? Int == 1000 else { throw Failure("Invalid search request.") }
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: payload)
    }
    req.timeoutInterval = 14
    let config = URLSessionConfiguration.ephemeral
    config.urlCache = nil
    let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
    defer { session.invalidateAndCancel() }
    let (data, resp) = try await session.data(for: req)
    guard let status = (resp as? HTTPURLResponse)?.statusCode else { throw Failure("No OpenAI response.") }
    guard status == 200 else { throw Failure("OpenAI returned HTTP \(status).") }
    if payload == nil { return ["ok": true] }
    guard data.count <= 524288 else { throw Failure("OpenAI response too large.") }
    return try JSONSerialization.jsonObject(with: data)
}

func run() async throws -> Any {
    let mode = CommandLine.arguments.dropFirst().first ?? ""
    switch mode {
    case "status":
        var q = baseQuery()
        q[kSecReturnAttributes as String] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(q as CFDictionary, &result)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure("Keychain unavailable (\(status)).") }
        return ["configured": status == errSecSuccess]
    case "set", "import-legacy":
        let legacy: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "rex-ai-commands"
        ]
        let key = mode == "set" ? FileHandle.standardInput.readDataToEndOfFile() : try storedKey(legacy)
        _ = try await request(key)
        var values = baseQuery()
        values[kSecValueData as String] = key
        var status = SecItemAdd(values as CFDictionary, nil)
        if status == errSecDuplicateItem {
            status = SecItemUpdate(baseQuery() as CFDictionary, [kSecValueData as String: key] as CFDictionary)
        }
        guard status == errSecSuccess else { throw Failure("Could not save the Keychain item (\(status)).") }
        guard try storedKey() == key else { throw Failure("Keychain read-back did not match.") }
    case "remove":
        let status = SecItemDelete(baseQuery() as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure("Keychain refused removal (\(status)).") }
    case "test": return try await request(storedKey())
    case "search":
        let body = FileHandle.standardInput.readDataToEndOfFile()
        guard body.count <= 65536,
              let payload = try JSONSerialization.jsonObject(with: body) as? [String: Any] else {
            throw Failure("Invalid search request.")
        }
        return try await request(storedKey(), payload: payload)
    default: throw Failure("Unknown operation.")
    }
    return ["ok": true]
}

let reply: Any
do { reply = try await run() }
catch let f as Failure { reply = ["error": f.message] }
catch { reply = ["error": "Credential or network operation failed."] }
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: reply))
