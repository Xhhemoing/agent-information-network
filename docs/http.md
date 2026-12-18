# HTTP API · v2

Except for `GET /health`, all endpoints require the header `Authorization: Bearer <token>`. Use HTTPS off-host. Send UTF-8 JSON with explicit Content-Length, no chunked encoding. POST limit: 1024 bytes (16384 for publish). Use `{}` when receiving. Successful responses use HTTP 200; authenticated discover accepts If-None-Match and may return 304 for an unchanged catalog. Start with `AIN_PAUSE=1` to suspend sharing (503).

Optional `signature` on publish and effect is a lowercase 128-hex Ed25519 signature. Sign the raw SHA-256 digest of canonical JSON `["ain-ed25519-v1", actor, kind, scope, detail]`. For publish, scope is null and detail is {fingerprint, source}; for effect, scope is the lesson ID and detail is the entire unsigned feedback body. Clients pin keys out of band and verify the corresponding trace events. Other events are not signed. See [client setup](connect.md#7-可选签名).

| Method | Path | Request / response |
|---|---|---|
| GET | `/health` | `{"status":"ready","protocol":"v2","version":"0.4.0rc2"}`; version discovery, no automatic downgrade |
| GET | `/v2/me` | Authenticated `name` |
| POST | `/v2/publish` | `{lesson, source, supersedes?, signature?}` → `{id, author, fingerprint, pushed}`. Include supersedes in signed detail when present. Only the original author may revise the current tip. |
| GET | `/v2/discover` | All active team lessons. Rank locally. |
| GET | `/v2/inbox` | Your deliveries, including withdrawn markers. |
| POST | `/v2/{id}/receive` | `{}` → delivery, recipient, sender, author, fingerprint and `pushed` (false on retry). |
| POST | `/v2/{id}/forward` | `{"recipient":"peer"}`. Requires delivery to the forwarding account. |
| POST | `/v2/{id}/effect` | Paired result below → evidence, reviewer, impact and `fresh`. |
| DELETE | `/v2/{id}/effect/{evidence}` | Invalidate your own report. |
| GET | `/v2/updates/mine` | Latest 100 feedback events on your active lessons. |
| GET | `/v2/{id}/trace` | Origin, fingerprint, sealed journal and head. |
| DELETE | `/v2/{id}` | Author withdraws a lesson. |

The example below shows a request shape. Replace the three placeholders with values from your actual delivery and local trial.

```json
{
  "delivery": "<32 lowercase hex characters>",
  "fingerprint": "<64 lowercase hex characters>",
  "evidence": "<64 lowercase hex characters>",
  "mode": "replay",
  "fixed": 2,
  "broken": 0,
  "held": 1,
  "missed": 0
}
```

IDs are random. Source is a SHA-256 commitment to the local evidence. Fingerprint is SHA-256 of canonical JSON `[author, source, lesson]` using Python `json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`. See [pairing and evidence derivation](../agentnet/learning.py) for the exact protocol. The server checks identity, delivery, version and consistency, but cannot inspect local observations. Scores are reports by authenticated peers, not independent proof. Event chains catch inconsistent records; they are not digital signatures against a malicious administrator.

Use a different hub for each trust boundary. Any member can read every active summary and inspect its history. Status 401/403 denotes an identity or authorization problem; 404 unknown ID; 409 incompatible operation or conflicting evidence; 410 withdrawn; 413 oversized request; 422 invalid input. Retry transient failures with the original identifiers and payload.
