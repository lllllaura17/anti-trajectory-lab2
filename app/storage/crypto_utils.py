import base64
import hashlib
import hmac
import os
import secrets

# Пытаемся использовать стандартный cryptography.fernet; если не установлен — надёжный HMAC-CTR fallback
try:
    from cryptography.fernet import Fernet
    HAS_CRYPTOGRAPHY = True
except ImportError:
    HAS_CRYPTOGRAPHY = False


KEY_FILE = "lab4_master.key"


def load_or_create_key(path: str = KEY_FILE):
    """Читает или создаёт мастер-ключ. Файл ключа имеет права 0600."""
    if os.path.exists(path):
        with open(path, "rb") as f:
            raw = f.read().strip()
        os.chmod(path, 0o600)
        return raw
    if HAS_CRYPTOGRAPHY:
        key = Fernet.generate_key()
    else:
        key = base64.urlsafe_b64encode(secrets.token_bytes(32))
    with open(path, "wb") as f:
        f.write(key)
    os.chmod(path, 0o600)
    return key


class Cipher:
    """
    Обёртка шифрования конфиденциальных полей.
    При наличии cryptography использует Fernet (AES-128-CBC + HMAC-SHA256).
    Fallback: Encrypt-then-MAC на HMAC-SHA256 + SHA256-CTR (совместимый интерфейс).
    """

    def __init__(self, key_bytes: bytes):
        self.key_bytes = key_bytes
        self.backend = "Fernet(AES-128-CBC+HMAC)" if HAS_CRYPTOGRAPHY else "Stdlib(HMAC-SHA256+CTR)"
        if HAS_CRYPTOGRAPHY:
            self._fernet = Fernet(key_bytes)
            self._enc_key = None
            self._mac_key = None
        else:
            raw = base64.urlsafe_b64decode(key_bytes)
            self._enc_key = hashlib.sha256(raw + b"enc").digest()
            self._mac_key = hashlib.sha256(raw + b"mac").digest()

    def encrypt_str(self, text: str) -> bytes:
        if text is None:
            return None
        data = text.encode("utf-8")
        return self.encrypt_bytes(data)

    def decrypt_str(self, token: bytes) -> str:
        if token is None:
            return None
        return self.decrypt_bytes(token).decode("utf-8")

    def encrypt_bytes(self, data: bytes) -> bytes:
        if HAS_CRYPTOGRAPHY:
            return self._fernet.encrypt(data)
        nonce = secrets.token_bytes(16)
        out = bytearray()
        counter = 0
        while len(out) < len(data):
            block = hashlib.sha256(self._enc_key + nonce + counter.to_bytes(4, "big")).digest()
            out.extend(block)
            counter += 1
        cipher_text = bytes(a ^ b for a, b in zip(data, out))
        mac = hmac.new(self._mac_key, nonce + cipher_text, hashlib.sha256).digest()
        return b"STDLIB1:" + nonce + mac + cipher_text

    def decrypt_bytes(self, token: bytes) -> bytes:
        if HAS_CRYPTOGRAPHY:
            return self._fernet.decrypt(token)
        if not token.startswith(b"STDLIB1:"):
            raise ValueError("Неизвестный формат шифротекста")
        body = token[len(b"STDLIB1:"):]
        nonce, mac, cipher_text = body[:16], body[16:48], body[48:]
        expected = hmac.new(self._mac_key, nonce + cipher_text, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, expected):
            raise ValueError("Нарушена целостность шифротекста (MAC не совпал)")
        out = bytearray()
        counter = 0
        stream = bytearray()
        while len(stream) < len(cipher_text):
            block = hashlib.sha256(self._enc_key + nonce + counter.to_bytes(4, "big")).digest()
            stream.extend(block)
            counter += 1
        plain = bytes(a ^ b for a, b in zip(cipher_text, stream))
        return plain


def hash_password(password: str, salt: bytes = None, iterations: int = 120_000) -> str:
    """PBKDF2-HMAC-SHA256. Формат: pbkdf2_sha256$iterations$salt_b64$hash_b64."""
    if salt is None:
        salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(
        iterations,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(dk).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iter_s, salt_b64, hash_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_s)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def encrypt_file(in_path: str, out_path: str, cipher: Cipher):
    with open(in_path, "rb") as f:
        data = f.read()
    with open(out_path, "wb") as f:
        f.write(cipher.encrypt_bytes(data))


def decrypt_file(in_path: str, out_path: str, cipher: Cipher):
    with open(in_path, "rb") as f:
        token = f.read()
    with open(out_path, "wb") as f:
        f.write(cipher.decrypt_bytes(token))