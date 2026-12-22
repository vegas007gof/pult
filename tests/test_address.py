import unittest

from pult.address import (
    ADDRESS_LENGTH,
    decode_address,
    encode_address,
    pretty_address,
)


class AddressTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        for ip, port in (
            ("192.168.1.10", 45454),
            ("127.0.0.1", 8000),
            ("203.0.114.25", 65535),
        ):
            code = encode_address(ip, port)
            self.assertEqual(len(code), ADDRESS_LENGTH)
            self.assertEqual(decode_address(code), (ip, port))

    def test_pretty_and_lowercase(self) -> None:
        code = encode_address("192.168.1.10", 45454)
        pretty = pretty_address(code)
        self.assertEqual(len(pretty), 19)
        self.assertEqual(decode_address(pretty.lower()), ("192.168.1.10", 45454))

    def test_crockford_lookalikes(self) -> None:
        code = encode_address("127.0.0.1", 45454)
        self.assertEqual(decode_address(code.replace("0", "O")), ("127.0.0.1", 45454))

    def test_bad_checksum(self) -> None:
        code = encode_address("192.168.1.10", 45454)
        broken = ("A" if code[-1] != "A" else "B").join([code[:-1], ""])
        with self.assertRaises(ValueError):
            decode_address(broken)

    def test_bad_length(self) -> None:
        with self.assertRaises(ValueError):
            decode_address("ABC")

    def test_bad_ip_and_port(self) -> None:
        with self.assertRaises(ValueError):
            encode_address("999.0.0.1", 45454)
        with self.assertRaises(ValueError):
            encode_address("127.0.0.1", 0)


if __name__ == "__main__":
    unittest.main()
