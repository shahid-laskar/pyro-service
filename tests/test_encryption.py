from app.encryption import decrypt, encrypt


def test_encrypt_decrypt_round_trip():
    secret = "test-secret-key"
    message = '{"hello":"world","amount":100}'

    encrypted = encrypt(message, secret)

    assert encrypted != message
    assert decrypt(encrypted, secret) == message
