
import hashlib
import hmac
import mimetypes
import os
import re
import time
import uuid
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode

import boto3
from botocore.exceptions import ClientError

from app.config import settings


class LocalStorage:
    def __init__(self):
        self.root = Path(settings.storage_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, data: bytes, extension: str = "wav") -> str:
        extension = re.sub(r"[^a-zA-Z0-9]", "", extension) or "wav"
        key = f"{uuid.uuid4().hex}.{extension}"
        path = self.root / key
        path.write_bytes(data)
        return key

    def read(self, key: str, expires: int, signature: str) -> bytes:
        if not self.verify(key, expires, signature):
            raise PermissionError("Invalid or expired download URL")

        safe_key = Path(key).name
        if safe_key != key:
            raise FileNotFoundError("File not found")

        path = self.root / safe_key
        if not path.is_file():
            raise FileNotFoundError("File not found")

        return path.read_bytes()

    def sign(self, key: str, expires: int) -> str:
        message = f"{key}:{expires}".encode()
        secret = settings.url_signing_secret.encode()
        return hmac.new(secret, message, hashlib.sha256).hexdigest()

    def verify(self, key: str, expires: int, signature: str) -> bool:
        if expires < int(time.time()):
            return False

        expected = self.sign(key, expires)
        return hmac.compare_digest(expected, signature)

    def signed_url(self, key: str, ttl: int = 3600) -> str:
        expires = int(time.time()) + ttl
        signature = self.sign(key, expires)
        query = urlencode({"expires": expires, "signature": signature})
        return f"{settings.public_base_url}/files/{key}?{query}"


class S3Storage:
    def __init__(self):
        if not settings.s3_bucket:
            raise RuntimeError("S3_BUCKET must be configured")

        self.bucket = settings.s3_bucket

        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url or None,
            aws_access_key_id=settings.s3_access_key or None,
            aws_secret_access_key=settings.s3_secret_key or None,
            region_name=settings.s3_region,
        )

    def save(self, data: bytes, extension: str = "wav") -> str:
        extension = re.sub(r"[^a-zA-Z0-9]", "", extension) or "wav"
        key = f"{uuid.uuid4().hex}.{extension}"

        content_type = (
            mimetypes.guess_type(f"audio.{extension}")[0]
            or "application/octet-stream"
        )

        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return key

    def read(self, key: str, expires: int, signature: str) -> bytes:
        if not self.verify(key, expires, signature):
            raise PermissionError("Invalid or expired download URL")

        if not re.fullmatch(r"[a-f0-9]{32}\.[a-zA-Z0-9]+", key):
            raise FileNotFoundError("File not found")

        try:
            response = self.client.get_object(
                Bucket=self.bucket,
                Key=key,
            )
            return response["Body"].read()
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            status_code = exc.response.get(
                "ResponseMetadata", {}
            ).get("HTTPStatusCode")

            if error_code in ("NoSuchKey", "404", "NotFound") or status_code == 404:
                raise FileNotFoundError("File not found") from exc

            raise

    def sign(self, key: str, expires: int) -> str:
        message = f"{key}:{expires}".encode()
        secret = settings.url_signing_secret.encode()
        return hmac.new(secret, message, hashlib.sha256).hexdigest()

    def verify(self, key: str, expires: int, signature: str) -> bool:
        if expires < int(time.time()):
            return False

        expected = self.sign(key, expires)
        return hmac.compare_digest(expected, signature)

    def signed_url(self, key: str, ttl: int = 3600) -> str:
        expires = int(time.time()) + ttl
        signature = self.sign(key, expires)
        query = urlencode({"expires": expires, "signature": signature})
        return f"{settings.public_base_url}/files/{key}?{query}"


_storage = None
_storage_lock = Lock()


def get_storage():
    global _storage

    if _storage is None:
        with _storage_lock:
            if _storage is None:
                backend = settings.storage_backend.lower()

                if backend == "local":
                    _storage = LocalStorage()
                elif backend in ("s3", "minio"):
                    _storage = S3Storage()
                else:
                    raise RuntimeError(
                        f"Unsupported storage backend: {backend}"
                    )

    return _storage
