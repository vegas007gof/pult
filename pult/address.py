from __future__ import annotations

import ipaddress

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
VERSION = 1
FLAGS_IPV4 = 0
ADDRESS_LENGTH = 16


def _crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def _encode_base32(data: bytes) -> str:
    value = int.from_bytes(data, "big")
    chars = []
    for shift in range(75, -1, -5):
        chars.append(ALPHABET[(value >> shift) & 31])
    return "".join(chars)


def _normalize(code: str) -> str:
    normalized = (
        code.strip()
        .upper()
        .replace("-", "")
        .replace(" ", "")
        .replace("I", "1")
        .replace("L", "1")
        .replace("O", "0")
    )
    if len(normalized) != ADDRESS_LENGTH:
        raise ValueError("Адрес должен состоять из 16 символов")
    for char in normalized:
        if char not in ALPHABET:
            raise ValueError(f"Недопустимый символ в адресе: {char}")
    return normalized


def _decode_base32(code: str) -> bytes:
    value = 0
    for char in _normalize(code):
        value = (value << 5) | ALPHABET.index(char)
    return value.to_bytes(10, "big")


def encode_address(ip: str, port: int) -> str:
    try:
        ip_obj = ipaddress.IPv4Address(ip)
    except ipaddress.AddressValueError as exc:
        raise ValueError("Нужен корректный IPv4-адрес") from exc

    if not 1 <= port <= 65535:
        raise ValueError("Порт должен быть от 1 до 65535")

    data = bytes([VERSION, FLAGS_IPV4]) + ip_obj.packed + port.to_bytes(2, "big")
    crc = _crc16(data).to_bytes(2, "big")
    return _encode_base32(data + crc)


def decode_address(code: str) -> tuple[str, int]:
    data = _decode_base32(code)

    version = data[0]
    flags = data[1]
    if version != VERSION:
        raise ValueError("Неизвестная версия адреса")
    if flags != FLAGS_IPV4:
        raise ValueError("Неизвестный формат адреса")

    expected_crc = _crc16(data[:8])
    actual_crc = int.from_bytes(data[8:10], "big")
    if expected_crc != actual_crc:
        raise ValueError("Адрес повреждён: не сходится контрольная сумма")

    ip = str(ipaddress.IPv4Address(data[2:6]))
    port = int.from_bytes(data[6:8], "big")
    if not 1 <= port <= 65535:
        raise ValueError("В адресе указан недопустимый порт")

    return ip, port


def pretty_address(code: str) -> str:
    normalized = _normalize(code)
    return "-".join(normalized[index:index + 4] for index in range(0, 16, 4))
