import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from document_storage import (
    DocumentStorageError,
    LocalDocumentStorage,
    NeonObjectStorage,
    StorageConfigurationError,
    get_document_storage,
    new_document_key,
)


class FakeS3Client:
    def __init__(self):
        self.uploaded = None
        self.deleted = []
        self.signed = None

    def put_object(self, **kwargs):
        self.uploaded = {
            **kwargs,
            "Body": kwargs["Body"].read(),
        }

    def delete_object(self, **kwargs):
        self.deleted.append(kwargs)

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        self.signed = (operation, Params, ExpiresIn)
        return "https://storage.example.invalid/signed"


class DocumentStorageTests(unittest.TestCase):
    def test_local_storage_round_trips_and_rejects_traversal_keys(self):
        with tempfile.TemporaryDirectory(prefix="document-storage-test-") as directory:
            source = Path(directory) / "source.png"
            source.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
            storage = LocalDocumentStorage(Path(directory) / "objects")
            key = new_document_key()

            storage.put_file(key, source, "image/png")

            self.assertEqual((Path(directory) / "objects" / key).read_bytes(), source.read_bytes())
            storage.delete(key)
            self.assertFalse((Path(directory) / "objects" / key).exists())
            with self.assertRaises(DocumentStorageError):
                storage.delete("../outside")

    def test_neon_storage_uses_private_bucket_credentials_and_short_url_ttl(self):
        client = FakeS3Client()
        storage = NeonObjectStorage(
            bucket="private-invoices",
            endpoint_url="https://storage.example.invalid",
            access_key_id="test-access-key",
            secret_access_key="test-secret-key",
            region="us-east-2",
            client=client,
        )
        key = new_document_key()

        with tempfile.TemporaryDirectory(prefix="document-storage-test-") as directory:
            source = Path(directory) / "invoice.pdf"
            source.write_bytes(b"%PDF-test")
            storage.put_file(key, source, "application/pdf")

        self.assertEqual(client.uploaded["Bucket"], "private-invoices")
        self.assertEqual(client.uploaded["Key"], key)
        self.assertEqual(client.uploaded["ContentType"], "application/pdf")
        self.assertEqual(client.uploaded["Body"], b"%PDF-test")
        self.assertEqual(
            storage.create_download_url(key, 300),
            "https://storage.example.invalid/signed",
        )
        self.assertEqual(client.signed[0], "get_object")
        self.assertEqual(client.signed[1], {"Bucket": "private-invoices", "Key": key})
        self.assertEqual(client.signed[2], 300)
        storage.delete(key)
        self.assertEqual(client.deleted, [{"Bucket": "private-invoices", "Key": key}])

    def test_neon_storage_rejects_missing_configuration(self):
        with patch.dict(os.environ, {"INVOICE_STORAGE_BACKEND": "neon"}, clear=True):
            with self.assertRaises(StorageConfigurationError):
                get_document_storage()

    def test_neon_presigned_url_ttl_is_capped_at_five_minutes(self):
        storage = NeonObjectStorage(
            bucket="private-invoices",
            endpoint_url="https://storage.example.invalid",
            access_key_id="test-access-key",
            secret_access_key="test-secret-key",
            region="us-east-2",
            client=FakeS3Client(),
        )
        with self.assertRaises(ValueError):
            storage.create_download_url(new_document_key(), 301)


if __name__ == "__main__":
    unittest.main()
