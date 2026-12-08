import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";

export const SESSION_COOKIE = "mr_session";

export interface Session {
  sid: string;
  /** Issued-at, epoch seconds. */
  iat: number;
}

const b64 = (b: Buffer) => b.toString("base64url");

function mac(secret: string, payload: string): Buffer {
  return createHmac("sha256", secret).update(payload).digest();
}

export function mintSession(secret: string, now = Math.floor(Date.now() / 1000)): { session: Session; cookie: string } {
  const session = { sid: randomBytes(16).toString("hex"), iat: now };
  const payload = `${session.sid}.${session.iat}`;
  return { session, cookie: `${payload}.${b64(mac(secret, payload))}` };
}

/** Returns the session when the signature is valid and younger than `ttlSeconds`. */
export function verifySession(cookie: string | undefined, secret: string, ttlSeconds: number, now = Math.floor(Date.now() / 1000)): Session | null {
  if (!cookie) return null;
  const parts = cookie.split(".");
  if (parts.length !== 3) return null;
  const [sid, iatStr, sig] = parts;
  if (!/^[a-f0-9]{32}$/.test(sid) || !/^\d+$/.test(iatStr)) return null;
  const expected = mac(secret, `${sid}.${iatStr}`);
  const given = Buffer.from(sig, "base64url");
  if (given.length !== expected.length || !timingSafeEqual(given, expected)) return null;
  const iat = Number(iatStr);
  if (now >= iat + ttlSeconds) return null;
  return { sid, iat };
}
