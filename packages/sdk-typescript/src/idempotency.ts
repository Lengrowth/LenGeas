/** Idempotency key helpers for value-changing commands. */

export function newIdempotencyKey(): string {
  const webCrypto = (
    globalThis as { crypto?: { randomUUID?: () => string } }
  ).crypto;
  const uuid = webCrypto?.randomUUID?.();
  return `idem-${uuid ?? fallbackUUID()}`;
}

function fallbackUUID(): string {
  const bytes = new Array<string>(16);
  for (let index = 0; index < 16; index += 1) {
    bytes[index] = Math.floor(Math.random() * 256).toString(16).padStart(2, "0");
  }
  bytes[6] = ((parseInt(bytes[6], 16) & 0x0f) | 0x70).toString(16);
  bytes[8] = ((parseInt(bytes[8], 16) & 0x3f) | 0x80).toString(16);
  return `${bytes.slice(0, 4).join("")}-${bytes.slice(4, 6).join("")}-${bytes
    .slice(6, 8)
    .join("")}-${bytes.slice(8, 10).join("")}-${bytes.slice(10, 16).join("")}`;
}

export function commandFingerprint(actionId: string, payload: Record<string, unknown>): string {
  const canonical = JSON.stringify({ action_id: actionId, payload });
  let hash = 0x811c9dc5;
  for (let index = 0; index < canonical.length; index += 1) {
    hash ^= canonical.charCodeAt(index);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return hash.toString(16).padStart(8, "0");
}
