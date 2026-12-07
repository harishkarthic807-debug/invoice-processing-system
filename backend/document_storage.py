import os
import shutil
import tempfile
import uuid
from pathlib import Path, PurePosixPath
from typing import Protocol

from botocore.exceptions import BotoCoreError, ClientError
from database import DATABASE_URL


class DocumentStorageError(RuntimeError):
    pass


class StorageConfigurationError(DocumentStorageError):
    pass


class DocumentStorage(Protocol):
    backend_name: str

    def put_file(self, key: str, file_path: str | Path, content_type: str) -> None: ...

    def delete(self, key: str) -> None: ...

    def create_download_url(self, key: str, expires_in: int) -> str: ...


def new_document_key() -> str:
    return f"invoices/{uuid.uuid4().hex}"


def _safe_key_parts(key: str) -> tuple[str, ...]:
    path = PurePosixPath(key)
    if (
        "\\" in key
        or path.is_absolute()
        or not path.parts
        or any(part in {"", ".", ".."} for part in key.split("/"))
    ):
        raise DocumentStorageError("Invalid invoice document key.")
    return path.parts


class LocalDocumentStorage:
    backend_name = "local"

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def _path_for(self, key: str) -> Path:
        target = self.root.joinpath(*_safe_key_parts(key)).resolve()
        if target == self.root or self.root not in target.parents:
            raise DocumentStorageError("Invalid invoice document key.")
        return target

    def get_path(self, key: str) -> Path:
        return self._path_for(key)

    def put_file(self, key: str, file_path: str | Path, content_type: str) -> None:
        target = self._path_for(key)
        temporary_path = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary_file:
                temporary_path = Path(temporary_file.name)
                with open(file_path, "rb") as source_file:
                    shutil.copyfileobj(source_file, temporary_file)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, target)
        except OSError as error:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    raise DocumentStorageError(
                        "Invoice document storage failed and its temporary file could not be removed."
                    ) from error
            raise DocumentStorageError("Invoice document could not be stored locally.") from error

    def delete(self, key: str) -> None:
        try:
            self._path_for(key).unlink(missing_ok=True)
        except OSError as error:
            raise DocumentStorageError("Invoice document could not be removed from local storage.") from error

    def create_download_url(self, key: str, expires_in: int) -> str:
        raise DocumentStorageError("Local document storage does not issue presigned URLs.")


class NeonObjectStorage:
    backend_name = "neon"

    def __init__(
        self,
        bucket: str,
        endpoint_url: str,
        access_key_id: str,
        secret_access_key: str,
        region: str,
        client=None,
    ):
        if not all((bucket, endpoint_url, access_key_id, secret_access_key, region)):
            raise StorageConfigurationError(
                "Neon document storage requires a bucket, endpoint, access key, secret key, and region."
            )
        self.bucket = bucket
        self.client = client or self._create_client(
            endpoint_url, access_key_id, secret_access_key, region
        )

    @staticmethod
    def _create_client(endpoint_url: str, access_key_id: str, secret_access_key: str, region: str):
        try:
            import boto3
            from botocore.config import Config
        except ImportError as error:
            raise StorageConfigurationError(
                "Neon document storage requires boto3. Install backend requirements."
            ) from error

        return boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            config=Config(s3={"addressing_style": "path"}),
        )

    def put_file(self, key: str, file_path: str | Path, content_type: str) -> None:
        try:
            with open(file_path, "rb") as source_file:
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=source_file,
                    ContentType=content_type,
                )
        except (BotoCoreError, ClientError, OSError) as error:
            raise DocumentStorageError("Invoice document could not be uploaded to Neon storage.") from error

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as error:
            raise DocumentStorageError("Invoice document cleanup failed in Neon storage.") from error

    def create_download_url(self, key: str, expires_in: int) -> str:
        if not 1 <= expires_in <= 300:
            raise ValueError("Presigned invoice document URLs must expire within five minutes.")
        try:
            return self.client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=expires_in,
            )
        except (BotoCoreError, ClientError) as error:
            raise DocumentStorageError("Could not create an invoice document download URL.") from error


def get_document_storage() -> DocumentStorage:
    configured_backend = os.getenv("INVOICE_STORAGE_BACKEND", "").strip().lower()
    if not configured_backend:
        configured_backend = "local" if DATABASE_URL.startswith("sqlite") else ""

    if configured_backend == "local":
        default_path = Path(__file__).resolve().parent / "local_document_store"
        root = os.getenv("INVOICE_DOCUMENT_STORAGE_PATH") or str(default_path)
        return LocalDocumentStorage(root)

    if configured_backend == "neon":
        return NeonObjectStorage(
            bucket=os.getenv("INVOICE_STORAGE_BUCKET", ""),
            endpoint_url=os.getenv("AWS_ENDPOINT_URL_S3", ""),
            access_key_id=os.getenv("AWS_ACCESS_KEY_ID", ""),
            secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", ""),
            region=os.getenv("AWS_REGION", ""),
        )

    if configured_backend:
        raise StorageConfigurationError(
            "INVOICE_STORAGE_BACKEND must be either 'local' or 'neon'."
        )
    raise StorageConfigurationError(
        "Set INVOICE_STORAGE_BACKEND=neon and its AWS_* settings for non-SQLite deployments."
    )
