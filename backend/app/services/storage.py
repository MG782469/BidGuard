"""Object storage for uploaded files: local folder or S3/MinIO. Bytes are encrypted before they leave the API."""

import io
from functools import cache

from app.config import settings
from app.security.crypto import decrypt_bytes, encrypt_bytes


@cache
def _s3():
    from minio import Minio

    client = Minio(settings.s3_endpoint, access_key=settings.s3_access_key, secret_key=settings.s3_secret_key,
                   secure=settings.s3_secure)
    if not client.bucket_exists(settings.s3_bucket):
        client.make_bucket(settings.s3_bucket)
    return client


def put(key: str, data: bytes) -> None:
    blob = encrypt_bytes(data)
    if settings.storage == "s3":
        _s3().put_object(settings.s3_bucket, key, io.BytesIO(blob), len(blob),
                         content_type="application/octet-stream")
        return
    path = settings.data_dir / "objects" / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)


def get(key: str) -> bytes:
    if settings.storage == "s3":
        response = _s3().get_object(settings.s3_bucket, key)
        try:
            blob = response.read()
        finally:
            response.close()
            response.release_conn()
    else:
        blob = (settings.data_dir / "objects" / key).read_bytes()
    return decrypt_bytes(blob)
