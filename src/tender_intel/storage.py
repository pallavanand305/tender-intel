"""Document payload storage. Local-directory backend for dev and tests, S3 for
prod; both are keyed by content hash, so storing the same document twice is a no-op."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Protocol

from tender_intel.config import get_settings


class Storage(Protocol):
    def put(self, key: str, data: bytes) -> str: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


def document_key(tender_id: int, data: bytes, suffix: str = ".pdf") -> str:
    return f"tenders/{tender_id}/{sha256(data).hexdigest()}{suffix}"


class LocalStorage:
    """Writes under a root directory. Used when TI_S3_LOCAL_ROOT is set."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        # Keys are generated internally, but a "..'" must never escape the root.
        target = (self.root / key).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise ValueError(f"storage key escapes root: {key}")
        return target

    def put(self, key: str, data: bytes) -> str:
        path = self._path(key)
        if path.exists():
            return key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()


class S3Storage:
    def __init__(self, bucket: str, client=None) -> None:
        self.bucket = bucket
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import boto3

            settings = get_settings()
            self._client = boto3.client(
                "s3",
                endpoint_url=settings.s3_endpoint_url,
                aws_access_key_id=settings.s3_access_key,
                aws_secret_access_key=settings.s3_secret_key,
            )
        return self._client

    def put(self, key: str, data: bytes) -> str:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data)
        return key

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def exists(self, key: str) -> bool:
        import botocore

        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
        except botocore.exceptions.ClientError:
            return False
        return True


def default_storage() -> Storage:
    settings = get_settings()
    if settings.s3_local_root:
        return LocalStorage(settings.s3_local_root)
    return S3Storage(settings.s3_bucket)
