
import secrets
import time

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_id(prefix: str) -> str:
    timestamp = int(time.time() * 1000)
    value = (timestamp << 80) | secrets.randbits(80)

    chars = []
    for _ in range(26):
        chars.append(ALPHABET[value & 31])
        value >>= 5

    return f"{prefix}_" + "".join(reversed(chars))
