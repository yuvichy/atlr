// atlr's calls to the local server (Foundation only, so the check in tests/site_check.swift can
// run it against a throwaway server): the two reads the notifications need, and the quick-add
// save that goes through the same PUT /api/state the page uses, with its If-Match revision.

import Foundation

enum SiteError: Error, Equatable, LocalizedError {
    case unreachable(String)
    case refused(String)
    case busy

    var errorDescription: String? {
        switch self {
        case .unreachable: return "atlr's server did not answer. Is it running?"
        case .refused(let why): return "The server refused it: \(why)"
        case .busy: return "The saved state kept changing. Try again."
        }
    }
}

struct SiteAPI: Sendable {
    let base: URL
    var session: URLSession = .shared
    /// One read-modify-write is tried this many times when another writer (the page) got in first.
    let attempts = 4

    private func request(_ path: String, method: String = "GET", timeout: TimeInterval = 10) -> URLRequest {
        var r = URLRequest(url: URL(string: path, relativeTo: base)!,
                           cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        r.httpMethod = method
        return r
    }

    private func send(_ r: URLRequest) async throws -> (Data, HTTPURLResponse) {
        do {
            let (data, response) = try await session.data(for: r)
            guard let http = response as? HTTPURLResponse else {
                throw SiteError.unreachable("no HTTP response")
            }
            return (data, http)
        } catch let e as SiteError {
            throw e
        } catch {
            throw SiteError.unreachable(error.localizedDescription)
        }
    }

    /// The program list the site is built from (about 10 MB).
    func catalog() async throws -> Data {
        let (data, http) = try await send(request("data.json", timeout: 60))
        guard http.statusCode == 200 else { throw SiteError.refused("data.json: \(http.statusCode)") }
        return data
    }

    /// The saved state (nil when none yet) and the revision to send back with a change.
    func state() async throws -> (Data?, String) {
        let (data, http) = try await send(request("api/state"))
        guard http.statusCode == 200 || http.statusCode == 204 else {
            throw SiteError.refused("state: \(http.statusCode)")
        }
        // No revision means no safe write: fail now rather than send an empty If-Match.
        guard let etag = http.value(forHTTPHeaderField: "ETag"), !etag.isEmpty else {
            throw SiteError.refused("the server sent no revision (ETag)")
        }
        return (http.statusCode == 200 ? data : nil, etag)
    }

    /// Adds the entry to the saved state: read, add, write with If-Match; a 412 (the page saved
    /// in between) reads again and retries.
    func add(_ entry: QuickEntry, now: Date = Date()) async throws {
        let id = newEntryID(now: now)
        for _ in 0..<attempts {
            let (data, etag) = try await state()
            var current: [String: Any]?
            if let data {
                guard let parsed = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                    throw SiteError.refused(SaveError.unreadable.localizedDescription)
                }
                current = parsed
            }
            let next: [String: Any]
            do { next = try addingEntry(entry, id: id, now: now, to: current) }
            catch { throw SiteError.refused(error.localizedDescription) }
            var put = request("api/state", method: "PUT")
            put.setValue("application/json", forHTTPHeaderField: "Content-Type")
            put.setValue(etag, forHTTPHeaderField: "If-Match")
            put.httpBody = try JSONSerialization.data(withJSONObject: next, options: [.sortedKeys])
            let (body, http) = try await send(put)
            switch http.statusCode {
            case 204: return
            case 412: continue
            default:
                let why = String(decoding: body, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
                throw SiteError.refused(why.isEmpty ? "HTTP \(http.statusCode)" : why)
            }
        }
        throw SiteError.busy
    }
}
