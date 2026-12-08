from app.infra.session import mint_session, verify_session

SECRET = "x" * 32


def test_round_trip():
    session, cookie = mint_session(SECRET, 1000)
    assert verify_session(cookie, SECRET, 3600, 1500) == session


def test_rejects_tampering_wrong_secret_and_expiry():
    _, cookie = mint_session(SECRET, 1000)
    sid, iat, sig = cookie.split(".")
    assert verify_session(f"{sid}.{int(iat) + 1}.{sig}", SECRET, 3600, 1500) is None
    assert verify_session(cookie, "y" * 32, 3600, 1500) is None
    assert verify_session(cookie, SECRET, 3600, 1000 + 3600) is None
    assert verify_session(None, SECRET, 3600) is None
