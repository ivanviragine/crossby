const LAST_SEEN_THROTTLE_MS = 60_000;

export class D1RelayStore {
  constructor(db) {
    this.db = db;
  }

  async putSnapshot({ payload, fetchedAt, receivedAt }) {
    await this.db
      .prepare(
        `INSERT INTO snapshots (id, payload_json, fetched_at, received_at)
         VALUES (1, ?1, ?2, ?3)
         ON CONFLICT(id) DO UPDATE SET
           payload_json = excluded.payload_json,
           fetched_at = excluded.fetched_at,
           received_at = excluded.received_at`
      )
      .bind(JSON.stringify(payload), fetchedAt, receivedAt)
      .run();
  }

  async getSnapshot() {
    const row = await this.db
      .prepare("SELECT payload_json, fetched_at, received_at FROM snapshots WHERE id = 1")
      .first();
    if (!row) {
      return null;
    }
    return {
      payload: JSON.parse(row.payload_json),
      fetched_at: row.fetched_at ?? null,
      received_at: row.received_at,
    };
  }

  async createPairingCode({ codeHash, labelHint, createdAt, expiresAtMs }) {
    const nowMs = Date.parse(createdAt);
    await this.db
      .prepare("DELETE FROM pairing_codes WHERE expires_at <= ?1 OR used_at IS NOT NULL")
      .bind(nowMs)
      .run();
    await this.db
      .prepare(
        `INSERT INTO pairing_codes (code_hash, label_hint, created_at, expires_at, used_at)
         VALUES (?1, ?2, ?3, ?4, NULL)`
      )
      .bind(codeHash, labelHint, createdAt, expiresAtMs)
      .run();
  }

  /**
   * Atomically marks an unexpired, unused pairing code as used.
   * Returns true only to the single caller that won the update.
   */
  async consumePairingCode(codeHash, nowMs) {
    const result = await this.db
      .prepare(
        `UPDATE pairing_codes
         SET used_at = ?1
         WHERE code_hash = ?2 AND used_at IS NULL AND expires_at > ?1`
      )
      .bind(nowMs, codeHash)
      .run();
    return Boolean(result?.meta?.changes === 1);
  }

  async createDevice({ id, label, tokenHash, createdAt }) {
    await this.db
      .prepare(
        `INSERT INTO devices (id, label, token_hash, created_at, last_seen_at)
         VALUES (?1, ?2, ?3, ?4, ?4)`
      )
      .bind(id, label, tokenHash, createdAt)
      .run();
  }

  async findDeviceByTokenHash(tokenHash) {
    return this.db
      .prepare(
        "SELECT id, label, created_at, last_seen_at FROM devices WHERE token_hash = ?1"
      )
      .bind(tokenHash)
      .first();
  }

  async touchDeviceLastSeen(id, currentLastSeenAt, nowIso) {
    const prevMs = currentLastSeenAt ? Date.parse(currentLastSeenAt) : 0;
    const nowMs = Date.parse(nowIso);
    if (Number.isFinite(prevMs) && nowMs - prevMs < LAST_SEEN_THROTTLE_MS) {
      return;
    }
    await this.db
      .prepare("UPDATE devices SET last_seen_at = ?1 WHERE id = ?2")
      .bind(nowIso, id)
      .run();
  }

  async listDevices() {
    const result = await this.db
      .prepare(
        "SELECT id, label, created_at, last_seen_at FROM devices ORDER BY created_at DESC"
      )
      .all();
    return result?.results ?? [];
  }

  async deleteDevice(id) {
    const result = await this.db
      .prepare("DELETE FROM devices WHERE id = ?1")
      .bind(id)
      .run();
    return Boolean(result?.meta?.changes === 1);
  }
}
