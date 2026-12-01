import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken

class Crypto():
  def derive_key(master_password: str | bytes, salt: bytes) -> bytes:
    password_bytes = (
        master_password.encode("utf-8")
        if isinstance(master_password, str)
        else master_password
    )

    key = hashlib.scrypt(
        password_bytes,
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )

    return base64.urlsafe_b64encode(key)

  def encrypt_secret(master_password: str, plaintext: str,) -> tuple[bytes, bytes]:
    """Возвращает (salt, encrypted_token)."""
    salt = os.urandom(16)
    key = Crypto.derive_key(master_password, salt)

    token = Fernet(key).encrypt(plaintext.encode("utf-8"))
    return salt, token


  def decrypt_secret(master_password: str, salt: bytes, token: bytes,) -> str:
    """Расшифровывает секрет или выбрасывает InvalidToken."""
    key = Crypto.derive_key(master_password, salt)

    try:
      plaintext = Fernet(key).decrypt(token)
      return plaintext.decode("utf-8")
    except InvalidToken:
      # raise ValueError("Invalid master password")
      return False