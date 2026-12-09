from auth_service.passwords import hash_password, verify_password


def test_hash_verify_roundtrip():
    h = hash_password("correct horse", 1000)
    assert verify_password("correct horse", h)


def test_wrong_password_rejected():
    assert not verify_password("nope", hash_password("correct horse", 1000))


def test_hashes_are_salted():
    assert hash_password("same", 1000) != hash_password("same", 1000)


def test_hash_does_not_contain_plaintext():
    assert "plainsecret" not in hash_password("plainsecret", 1000)


def test_malformed_hash_returns_false():
    assert not verify_password("x", "garbage")
    assert not verify_password("x", "md5$1$a$b")
