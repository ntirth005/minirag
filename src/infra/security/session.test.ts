import { describe, expect, it } from "vitest";
import { mintSession, verifySession } from "./session";

const secret = "x".repeat(32);

describe("session cookie", () => {
  it("round-trips a valid cookie", () => {
    const { session, cookie } = mintSession(secret, 1000);
    expect(verifySession(cookie, secret, 3600, 1500)).toEqual(session);
  });
  it("rejects tampering, wrong secret and expiry", () => {
    const { cookie } = mintSession(secret, 1000);
    const [sid, iat, sig] = cookie.split(".");
    expect(verifySession(`${sid}.${Number(iat) + 1}.${sig}`, secret, 3600, 1500)).toBeNull();
    expect(verifySession(cookie, "y".repeat(32), 3600, 1500)).toBeNull();
    expect(verifySession(cookie, secret, 3600, 1000 + 3600)).toBeNull();
    expect(verifySession(undefined, secret, 3600)).toBeNull();
  });
});
