import json
import os

from cryptography.fernet import Fernet
from dotenv import load_dotenv

load_dotenv()


def get_cipher() -> Fernet:
    key = os.environ["DATA_ENCRYPTION_KEY"]
    return Fernet(key.encode())


def encrypt_payload(payload: dict) -> bytes:
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")

    return get_cipher().encrypt(serialized)


def decrypt_payload(ciphertext: bytes) -> dict:
    plaintext = get_cipher().decrypt(ciphertext)

    return json.loads(plaintext.decode("utf-8"))