import base64
import unittest

from pult.auth import (
    compute_auth,
    create_nonce,
    create_password_record,
    derive_password_key,
    verify_auth,
)


class AuthTests(unittest.TestCase):
    def test_key_is_deterministic(self) -> None:
        salt, key_b64 = create_password_record("correct horse")
        key = base64.b64decode(key_b64)
        self.assertEqual(derive_password_key("correct horse", base64.b64decode(salt)), key)

    def test_auth_verifies_only_with_right_key(self) -> None:
        salt, key_b64 = create_password_record("секрет")
        key = base64.b64decode(key_b64)
        nonce = create_nonce()
        proof = compute_auth(key, nonce)
        self.assertTrue(verify_auth(key, nonce, proof))
        self.assertFalse(verify_auth(derive_password_key("другой", base64.b64decode(salt)), nonce, proof))

    def test_empty_proof(self) -> None:
        self.assertFalse(verify_auth(b"key", b"nonce", None))
        self.assertFalse(verify_auth(b"key", b"nonce", ""))


if __name__ == "__main__":
    unittest.main()
