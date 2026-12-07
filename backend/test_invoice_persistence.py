import json
import os
import sys
import tempfile
import types
import unittest
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pypdfium2 as pdfium
from PIL import Image


_TEST_DIRECTORY = tempfile.TemporaryDirectory(prefix="invoice-history-tests-")
os.environ["INVOICE_DATABASE_URL"] = f"sqlite:///{Path(_TEST_DIRECTORY.name) / 'invoices-test.db'}"
os.environ["APP_ENV"] = "development"
os.environ["CORS_ORIGINS"] = "http://localhost:5173"
_DOCUMENT_STORAGE_DIRECTORY = Path(_TEST_DIRECTORY.name) / "invoice-documents"
os.environ["INVOICE_STORAGE_BACKEND"] = "local"
os.environ["INVOICE_DOCUMENT_STORAGE_PATH"] = str(_DOCUMENT_STORAGE_DIRECTORY)

# API persistence tests do not need to initialize the OCR engine.
_ocr_stub = types.ModuleType("ocr_service")
_ocr_stub.extract_text = lambda _file_path: []
sys.modules["ocr_service"] = _ocr_stub

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from database import DATABASE_URL, SessionLocal, engine, init_db
from document_storage import DocumentStorageError, LocalDocumentStorage
from invoice_duplicate_detection import (
    normalize_invoice_number,
    normalize_invoice_number_compact,
    normalize_vendor_gstin,
    normalize_vendor_name,
)
import main as main_module
from main import app
from models import InvoiceAuditEvent, InvoiceRecord


def valid_invoice(**changes):
    invoice = {
        "source_filename": "invoice-sample.jpg",
        "invoice_number": "INV-DB-001",
        "invoice_date": "2026-11-26",
        "vendor_name": "Northwind Supplies",
        "vendor_gstin": "33ABCDE1234F1Z5",
        "customer_name": "Contoso India",
        "subtotal": 1000,
        "cgst": 90,
        "sgst": 90,
        "igst": None,
        "total_amount": 1180,
    }
    invoice.update(changes)
    return invoice


def make_image_bytes(image_format):
    image = Image.new("RGB", (24, 24), color="white")
    output = BytesIO()
    image.save(output, format=image_format)
    return output.getvalue()


def make_pdf_bytes(page_count):
    document = pdfium.PdfDocument.new()
    for _ in range(page_count):
        document.new_page(612, 792)
    output = BytesIO()
    document.save(output)
    document.close()
    return output.getvalue()


class InvoicePersistenceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.client = TestClient(app, headers={"Origin": "http://localhost:5173"})
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        engine.dispose()
        _TEST_DIRECTORY.cleanup()

    def setUp(self):
        with SessionLocal() as session:
            session.query(InvoiceAuditEvent).delete()
            session.query(InvoiceRecord).delete()
            session.commit()

    def test_production_configuration_requires_local_services(self):
        with patch.object(main_module, "APP_ENV", "production"), patch.object(
            main_module, "ALLOWED_ORIGINS", ()
        ), patch.object(main_module, "engine") as production_engine:
            production_engine.url.database = "/tmp/invoices.db"
            with self.assertRaisesRegex(RuntimeError, "CORS_ORIGINS"):
                main_module.validate_production_configuration()

            main_module.ALLOWED_ORIGINS = ("https://frontend.example",)
            production_engine.dialect.name = "postgresql"
            with patch.dict(
                os.environ,
                {
                    "INVOICE_DATABASE_URL": "sqlite:////tmp/invoices.db",
                    "INVOICE_STORAGE_BACKEND": "local",
                    "INVOICE_DOCUMENT_STORAGE_PATH": "/tmp/invoice-documents",
                },
            ):
                with self.assertRaisesRegex(RuntimeError, "local SQLite"):
                    main_module.validate_production_configuration()

                production_engine.dialect.name = "sqlite"
                with patch.dict(os.environ, {"INVOICE_STORAGE_BACKEND": "neon"}):
                    with self.assertRaisesRegex(RuntimeError, "INVOICE_STORAGE_BACKEND=local"):
                        main_module.validate_production_configuration()

                with patch.object(
                    main_module,
                    "get_document_storage",
                    side_effect=DocumentStorageError("local storage unavailable"),
                ):
                    with self.assertRaisesRegex(RuntimeError, "configuration is incomplete"):
                        main_module.validate_production_configuration()

                with patch.object(main_module, "get_document_storage", return_value=object()):
                    with self.assertRaisesRegex(RuntimeError, "local invoice document storage"):
                        main_module.validate_production_configuration()

                with patch.object(
                    main_module,
                    "get_document_storage",
                    return_value=LocalDocumentStorage("/tmp/invoice-documents"),
                ):
                    main_module.validate_production_configuration()

                with patch.object(main_module, "OLLAMA_BASE_URL", "https://api.example/ollama"):
                    with self.assertRaisesRegex(RuntimeError, "local Ollama"):
                        main_module.validate_production_configuration()

    def test_schema_verification_does_not_initialize_an_empty_sqlite_file(self):
        with tempfile.TemporaryDirectory() as directory:
            empty_database = Path(directory) / "empty.db"
            empty_database.touch()
            test_engine = create_engine(f"sqlite:///{empty_database}")
            try:
                with self.assertRaisesRegex(RuntimeError, "schema is not initialized"):
                    main_module.verify_schema(test_engine)
                self.assertEqual(inspect(test_engine).get_table_names(), [])
            finally:
                test_engine.dispose()

            missing_database = Path(directory) / "missing.db"
            missing_engine = create_engine(f"sqlite:///{missing_database}")
            try:
                with self.assertRaisesRegex(RuntimeError, "does not exist"):
                    main_module.verify_schema(missing_engine)
                self.assertFalse(missing_database.exists())
            finally:
                missing_engine.dispose()

    def test_invoice_apis_work_without_authentication(self):
        self.assertEqual(self.client.get("/api/invoices").status_code, 200)
        created = self.client.post(
            "/api/invoices",
            json=valid_invoice(invoice_number="INV-NO-AUTH-001"),
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.assertNotIn("set-cookie", created.headers)

        invoice_id = created.json()["id"]
        viewed = self.client.get(f"/api/invoices/{invoice_id}")
        self.assertEqual(viewed.status_code, 200, viewed.text)
        updated = self.client.put(
            f"/api/invoices/{invoice_id}",
            json={"vendor_name": "Updated without login"},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["vendor_name"], "Updated without login")
        self.assertEqual(self.client.get(f"/api/invoices/{invoice_id}/audit").status_code, 200)

        deleted = self.client.delete(f"/api/invoices/{invoice_id}")
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertEqual(self.client.get(f"/api/invoices/{invoice_id}").status_code, 404)
        for path, method in (
            ("/api/auth/login", self.client.post),
            ("/api/auth/session", self.client.get),
            ("/api/auth/logout", self.client.post),
        ):
            self.assertEqual(method(path).status_code, 404)

    def test_document_download_does_not_require_authentication(self):
        created = self.client.post("/api/invoices", json=valid_invoice()).json()

        with SessionLocal() as session:
            record = session.get(InvoiceRecord, created["id"])
            record.document_storage_backend = "neon"
            record.document_storage_key = "invoices/private-key"
            record.document_content_type = "application/pdf"
            session.commit()

        class FakeNeonStorage:
            backend_name = "neon"

            def __init__(self):
                self.signed_keys = []

            def create_download_url(self, key, expires_in):
                self.signed_keys.append((key, expires_in))
                return "https://storage.example.invalid/signed"

        storage = FakeNeonStorage()
        with patch("main.get_document_storage", return_value=storage):
            downloaded = self.client.get(
                f"/api/invoices/{created['id']}/document",
                follow_redirects=False,
            )
            self.assertEqual(downloaded.status_code, 302)
            self.assertEqual(storage.signed_keys, [("invoices/private-key", 60)])
            self.assertEqual(self.client.get("/api/invoices/99999/document").status_code, 404)

    def test_create_update_search_filter_and_pagination(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        create_response = self.client.post(
            "/api/invoices",
            json=valid_invoice(),
            headers={"Idempotency-Key": "test-create-001"},
        )
        self.assertEqual(create_response.status_code, 201)
        created = create_response.json()
        self.assertEqual(created["validation_status"], "valid")
        self.assertEqual(created["submission_status"], "not_submitted")
        self.assertNotIn("file_data", created)
        self.assertEqual(self.client.get(f"/api/invoices/{created['id']}").json()["id"], created["id"])

        retry_response = self.client.post(
            "/api/invoices",
            json=valid_invoice(),
            headers={"Idempotency-Key": "test-create-001"},
        )
        self.assertEqual(retry_response.status_code, 201)
        self.assertEqual(retry_response.json()["id"], created["id"])

        update_response = self.client.put(
            f"/api/invoices/{created['id']}",
            json={"invoice_number": "INV-DB-UPDATED", "vendor_name": "Northwind Hardware"},
        )
        self.assertEqual(update_response.status_code, 200)
        updated = update_response.json()
        self.assertEqual(updated["id"], created["id"])
        self.assertEqual(updated["invoice_number"], "INV-DB-UPDATED")
        self.assertEqual(updated["validation_status"], "valid")
        self.assertGreaterEqual(updated["updated_at"], created["updated_at"])

        invoice_search = self.client.get("/api/invoices", params={"q": "INV-DB-UPDATED"})
        self.assertEqual(invoice_search.json()["total"], 1)
        vendor_search = self.client.get("/api/invoices", params={"q": "northwind"})
        self.assertEqual(vendor_search.json()["items"][0]["vendor_name"], "Northwind Hardware")

        filtered = self.client.get(
            "/api/invoices",
            params={"validation_status": "valid", "submission_status": "not_submitted", "limit": 1},
        )
        self.assertEqual(filtered.json()["total"], 1)
        self.assertEqual(len(filtered.json()["items"]), 1)
        self.assertEqual(self.client.get("/api/invoices/99999").status_code, 404)

        second_response = self.client.post(
            "/api/invoices",
            json=valid_invoice(invoice_number="INV-DB-002", vendor_name="Fabrikam Parts"),
        )
        self.assertEqual(second_response.status_code, 201)
        first_page = self.client.get("/api/invoices", params={"limit": 1, "offset": 0}).json()
        second_page = self.client.get("/api/invoices", params={"limit": 1, "offset": 1}).json()
        self.assertEqual(first_page["total"], 2)
        self.assertEqual(len(first_page["items"]), 1)
        self.assertEqual(len(second_page["items"]), 1)
        self.assertNotEqual(first_page["items"][0]["id"], second_page["items"][0]["id"])

    def test_create_invoice_with_document_persists_file_and_metadata(self):
        image_bytes = make_image_bytes("PNG")
        response = self.client.post(
            "/api/invoices/with-document",
            data={"invoice_json": json.dumps(valid_invoice())},
            files={"file": ("invoice.png", image_bytes, "image/png")},
            headers={"Idempotency-Key": "document-create-001"},
        )

        self.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        self.assertTrue(data["document_available"])
        self.assertEqual(data["document_content_type"], "image/png")
        self.assertEqual(data["document_size_bytes"], len(image_bytes))
        self.assertNotIn("document_storage_key", data)
        self.assertEqual(data["source_filename"], "invoice.png")

        with SessionLocal() as session:
            record = session.get(InvoiceRecord, data["id"])
            self.assertEqual(record.document_storage_backend, "local")
            stored_path = _DOCUMENT_STORAGE_DIRECTORY / record.document_storage_key
            self.assertEqual(stored_path.read_bytes(), image_bytes)

        downloaded = self.client.get(f"/api/invoices/{data['id']}/document")
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded.content, image_bytes)
        self.assertEqual(downloaded.headers["cache-control"], "no-store")

        retry = self.client.post(
            "/api/invoices/with-document",
            data={"invoice_json": json.dumps(valid_invoice())},
            files={"file": ("invoice.png", image_bytes, "image/png")},
            headers={"Idempotency-Key": "document-create-001"},
        )
        self.assertEqual(retry.status_code, 201, retry.text)
        self.assertEqual(retry.json()["id"], data["id"])
        self.assertEqual(
            sum(path.is_file() for path in _DOCUMENT_STORAGE_DIRECTORY.rglob("*")),
            1,
        )

    def test_document_storage_failure_does_not_save_invoice(self):
        class FailingStorage:
            backend_name = "local"

            def __init__(self):
                self.deleted = []

            def put_file(self, key, file_path, content_type):
                raise DocumentStorageError("storage unavailable")

            def delete(self, key):
                self.deleted.append(key)

            def create_download_url(self, key, expires_in):
                raise AssertionError("Download URL should not be requested.")

        storage = FailingStorage()
        with patch("main.get_document_storage", return_value=storage):
            response = self.client.post(
                "/api/invoices/with-document",
                data={"invoice_json": json.dumps(valid_invoice())},
                files={"file": ("invoice.png", make_image_bytes("PNG"), "image/png")},
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(len(storage.deleted), 1)
        with SessionLocal() as session:
            self.assertEqual(session.query(InvoiceRecord).count(), 0)

    def test_database_failure_cleans_uploaded_document(self):
        before = {
            path
            for path in _DOCUMENT_STORAGE_DIRECTORY.rglob("*")
            if path.is_file()
        }
        with patch(
            "main.create_invoice_record_and_events",
            side_effect=SQLAlchemyError("synthetic database failure"),
        ):
            response = self.client.post(
                "/api/invoices/with-document",
                data={"invoice_json": json.dumps(valid_invoice())},
                files={"file": ("invoice.png", make_image_bytes("PNG"), "image/png")},
            )

        self.assertEqual(response.status_code, 500)
        after = {
            path
            for path in _DOCUMENT_STORAGE_DIRECTORY.rglob("*")
            if path.is_file()
        }
        self.assertEqual(after, before)
        with SessionLocal() as session:
            self.assertEqual(session.query(InvoiceRecord).count(), 0)

    def test_financial_integrity_data_is_saved_and_returned(self):
        invoice = valid_invoice(
            discount=50,
            freight=20,
            additional_charges=10,
            line_items=[{"description": "Service", "quantity": 1, "unit_price": 1000, "amount": 1000}],
        )
        response = self.client.post("/api/invoices", json=invoice)
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["financial_integrity"]["status"], "FAIL")
        self.assertEqual(data["line_items"], invoice["line_items"])
        loaded = self.client.get(f"/api/invoices/{data['id']}").json()
        self.assertEqual(loaded["financial_integrity"], data["financial_integrity"])

    def test_archive_reviewed_invoice_hides_it_but_preserves_audit(self):
        created = self.client.post("/api/invoices", json=valid_invoice()).json()
        review = self.client.post(
            f"/api/invoices/{created['id']}/document-review",
            json={
                "page_count": 1,
                "pages_reviewed": [1],
                "warning_count": 0,
                "conflict_fields": [],
                "primary_copy_group_id": "invoice-1-original",
            },
        )
        self.assertEqual(review.status_code, 200)

        archived = self.client.delete(f"/api/invoices/{created['id']}")
        self.assertEqual(archived.status_code, 204)
        self.assertEqual(self.client.get(f"/api/invoices/{created['id']}").status_code, 404)
        self.assertEqual(self.client.get("/api/invoices").json()["total"], 0)
        self.assertEqual(
            self.client.get("/api/invoices/stats").json(),
            {
                "total_invoices": 0,
                "pending_review": 0,
                "validated": 0,
                "submitted": 0,
                "duplicate_alerts": 0,
            },
        )

        events = self.client.get(f"/api/invoices/{created['id']}/audit")
        self.assertEqual(events.status_code, 200)
        event_types = [event["event_type"] for event in events.json()]
        self.assertIn("document_reviewed", event_types)
        self.assertIn("invoice_archived", event_types)
        archived_records = self.client.get("/api/invoices", params={"include_archived": "true"}).json()
        self.assertEqual(archived_records["total"], 1)
        self.assertIsNotNone(archived_records["items"][0]["archived_at"])

    def test_archive_nonexistent_invoice_returns_not_found(self):
        response = self.client.delete("/api/invoices/99999")
        self.assertEqual(response.status_code, 404)

    def test_invoice_cannot_be_archived_during_finance_submission(self):
        created = self.client.post("/api/invoices", json=valid_invoice()).json()
        with SessionLocal() as session:
            record = session.get(InvoiceRecord, created["id"])
            record.submission_in_progress = True
            session.commit()

        response = self.client.delete(f"/api/invoices/{created['id']}")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.client.get("/api/invoices").json()["total"], 1)

    def test_archived_invoice_is_excluded_from_future_duplicate_checks(self):
        original = self.client.post("/api/invoices", json=valid_invoice()).json()
        self.assertEqual(self.client.delete(f"/api/invoices/{original['id']}").status_code, 204)

        replacement = self.client.post("/api/invoices", json=valid_invoice()).json()
        self.assertEqual(replacement["duplicate_status"], "no_duplicate")
        self.assertEqual(replacement["duplicate_matches"], [])

    def test_archiving_duplicate_rechecks_active_records_and_audits_change(self):
        original = self.client.post("/api/invoices", json=valid_invoice()).json()
        duplicate = self.client.post("/api/invoices", json=valid_invoice()).json()
        self.assertEqual(duplicate["duplicate_status"], "confirmed_duplicate")
        self.assertEqual(duplicate["duplicate_matches"][0]["invoice_id"], original["id"])

        self.assertEqual(self.client.delete(f"/api/invoices/{original['id']}").status_code, 204)
        refreshed = self.client.get(f"/api/invoices/{duplicate['id']}").json()
        self.assertEqual(refreshed["duplicate_status"], "no_duplicate")
        self.assertEqual(refreshed["duplicate_matches"], [])
        event_types = [
            event["event_type"]
            for event in self.client.get(f"/api/invoices/{duplicate['id']}/audit").json()
        ]
        self.assertIn("duplicate_rechecked", event_types)

    def test_identifier_normalization(self):
        self.assertEqual(normalize_invoice_number("  inv-００7 / A "), "INV-007/A")
        self.assertEqual(normalize_invoice_number_compact("INV-007 / A"), "INV007A")
        self.assertEqual(normalize_vendor_name("  NORTHWIND-Supplies, Inc. "), "northwind supplies inc")
        self.assertEqual(normalize_vendor_gstin(" 33 abcde1234f1z5 "), "33ABCDE1234F1Z5")

    def test_gstin_matching_possible_name_matching_and_different_vendors(self):
        first = self.client.post("/api/invoices", json=valid_invoice()).json()
        same_vendor = self.client.post(
            "/api/invoices",
            json=valid_invoice(invoice_number=" inv-db-001 ", vendor_name="Northwind Updated"),
        ).json()
        self.assertEqual(same_vendor["duplicate_status"], "confirmed_duplicate")
        self.assertEqual(same_vendor["duplicate_matches"][0]["invoice_id"], first["id"])

        different_vendor = self.client.post(
            "/api/invoices",
            json=valid_invoice(vendor_name="Contoso Parts", vendor_gstin="27ABCDE1234F1Z5"),
        ).json()
        self.assertEqual(different_vendor["duplicate_status"], "no_duplicate")

        possible = self.client.post(
            "/api/invoices",
            json=valid_invoice(vendor_gstin=None),
        ).json()
        self.assertEqual(possible["duplicate_status"], "possible_duplicate")
        self.assertIn("vendor_name_match_without_two_gstins", possible["duplicate_matches"][0]["evidence"])
        confirmed_filter = self.client.get("/api/invoices", params={"duplicate_status": "confirmed_duplicate"}).json()
        possible_filter = self.client.get("/api/invoices", params={"duplicate_status": "possible_duplicate"}).json()
        self.assertEqual([item["id"] for item in confirmed_filter["items"]], [same_vendor["id"]])
        self.assertEqual([item["id"] for item in possible_filter["items"]], [possible["id"]])
        self.assertEqual(self.client.get("/api/invoices/stats").json()["duplicate_alerts"], 2)

    def test_ocr_upload_returns_duplicate_evidence(self):
        self.client.post("/api/invoices", json=valid_invoice())
        with tempfile.TemporaryDirectory(prefix="invoice-ocr-upload-") as upload_directory:
            with patch("tempfile.tempdir", upload_directory), patch(
                "main.extract_document_text",
                return_value=[
                    {"text": "TAX INVOICE", "confidence": 0.98, "page_number": 1},
                    {"text": "Invoice Number: INV-DB-001", "confidence": 0.98, "page_number": 1},
                    {"text": "Vendor GSTIN: 33ABCDE1234F1Z5", "confidence": 0.98, "page_number": 1},
                    {"text": "Invoice Date: 26-11-2026", "confidence": 0.98, "page_number": 1},
                    {"text": "Grand Total: INR 1,180.00", "confidence": 0.98, "page_number": 1},
                ],
            ), patch("main.extract_invoice_fields", return_value=valid_invoice()):
                response = self.client.post(
                    "/api/invoice/upload",
                    files={"file": ("duplicate.jpg", make_image_bytes("JPEG"), "image/jpeg")},
                )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["filename"], "duplicate.jpg")
        self.assertEqual(response.json()["duplicate_check"]["classification"], "confirmed_duplicate")
        self.assertEqual(response.json()["duplicate_check"]["matches"][0]["invoice_number"], "INV-DB-001")

    def test_upload_groups_invoice_copies_extracts_the_clearest_copy_and_returns_analysis(self):
        page_lines = []
        for page_number, copy_type, confidence in (
            (1, "Original for Recipient", 0.61),
            (2, "Duplicate for Transporter", 0.98),
            (3, "Triplicate for Supplier", 0.83),
        ):
            page_lines.extend([
                {"text": "TAX INVOICE", "confidence": confidence, "page_number": page_number},
                {"text": copy_type, "confidence": confidence, "page_number": page_number},
                {"text": "Invoice Number: INV-DB-001", "confidence": confidence, "page_number": page_number},
                {"text": "Invoice Date: 26-11-2026", "confidence": confidence, "page_number": page_number},
                {"text": "Vendor GSTIN: 33ABCDE1234F1Z5", "confidence": confidence, "page_number": page_number},
                {"text": "Grand Total: INR 1,180.00", "confidence": confidence, "page_number": page_number},
            ])

        with patch("main.extract_document_text", return_value=page_lines), patch(
            "main.extract_invoice_fields", return_value=valid_invoice()
        ) as extraction:
            response = self.client.post(
                "/api/invoice/upload",
                files={"file": ("copies.png", make_image_bytes("PNG"), "image/png")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        analysis = response.json()["document_analysis"]
        self.assertEqual(analysis["page_count"], 3)
        self.assertEqual(len(analysis["copy_groups"]), 3)
        self.assertEqual(analysis["pages"][1]["copy_type"], "duplicate")
        self.assertEqual(analysis["extraction_page_numbers"], [2])
        self.assertEqual({line["page_number"] for line in extraction.call_args.args[0]}, {2})
        self.assertEqual(response.json()["structured_invoice"]["invoice_number"], "INV-DB-001")

    def test_upload_surfaces_multiple_invoice_identities_instead_of_extracting_one(self):
        page_lines = [
            {"text": "TAX INVOICE", "confidence": 0.96, "page_number": 1},
            {"text": "Invoice Number: INV-101", "confidence": 0.96, "page_number": 1},
            {"text": "Vendor GSTIN: 33ABCDE1234F1Z5", "confidence": 0.96, "page_number": 1},
            {"text": "Invoice Date: 26-11-2026", "confidence": 0.96, "page_number": 1},
            {"text": "Grand Total: INR 1,180.00", "confidence": 0.96, "page_number": 1},
            {"text": "TAX INVOICE", "confidence": 0.96, "page_number": 2},
            {"text": "Invoice Number: INV-102", "confidence": 0.96, "page_number": 2},
            {"text": "Vendor GSTIN: 33ABCDE1234F1Z5", "confidence": 0.96, "page_number": 2},
            {"text": "Invoice Date: 26-11-2026", "confidence": 0.96, "page_number": 2},
            {"text": "Grand Total: INR 2,360.00", "confidence": 0.96, "page_number": 2},
        ]
        with patch("main.extract_document_text", return_value=page_lines), patch(
            "main.extract_invoice_fields"
        ) as extraction:
            response = self.client.post(
                "/api/invoice/upload",
                files={"file": ("two-invoices.png", make_image_bytes("PNG"), "image/png")},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("INV-101", response.json()["detail"]["message"])
        self.assertIn("INV-102", response.json()["detail"]["message"])
        self.assertTrue(response.json()["detail"]["document_analysis"]["multiple_invoices_detected"])
        extraction.assert_not_called()

    def test_upload_rejects_supporting_document_without_an_invoice_page(self):
        page_lines = [
            {"text": "E-WAY BILL", "confidence": 0.96, "page_number": 1},
            {"text": "E-way Bill Number: 181000123456", "confidence": 0.96, "page_number": 1},
            {"text": "Vehicle Number: TN09AB1234", "confidence": 0.96, "page_number": 1},
        ]
        with patch("main.extract_document_text", return_value=page_lines), patch(
            "main.extract_invoice_fields"
        ) as extraction:
            response = self.client.post(
                "/api/invoice/upload",
                files={"file": ("supporting-document.png", make_image_bytes("PNG"), "image/png")},
            )

        self.assertEqual(response.status_code, 422)
        self.assertIn("No invoice", response.json()["detail"]["message"])
        self.assertEqual(
            response.json()["detail"]["document_analysis"]["pages"][0]["document_type"],
            "eway_bill",
        )
        extraction.assert_not_called()

    def test_upload_accepts_invoice_copies_with_interleaved_eway_pages(self):
        page_lines = []
        for page_number, copy_type, confidence in (
            (1, "Original for Recipient", 0.66),
            (3, "Duplicate for Transporter", 0.98),
            (5, "Triplicate for Supplier", 0.82),
        ):
            page_lines.extend([
                {"text": "TAX INVOICE", "confidence": confidence, "page_number": page_number},
                {"text": copy_type, "confidence": confidence, "page_number": page_number},
                {"text": "Invoice Number: INV-DB-001", "confidence": confidence, "page_number": page_number},
                {"text": "Invoice Date: 26-11-2026", "confidence": confidence, "page_number": page_number},
                {"text": "Vendor GSTIN: 33ABCDE1234F1Z5", "confidence": confidence, "page_number": page_number},
                {"text": "Buyer GSTIN: 27PQRSX1234A1Z9", "confidence": confidence, "page_number": page_number},
                {"text": "Grand Total: INR 1,180.00", "confidence": confidence, "page_number": page_number},
            ])
        for page_number, eway_number in ((2, "181000123456"), (4, "181000123457"), (6, "181000123458")):
            page_lines.extend([
                {"text": "E-Way Bill", "confidence": 0.97, "page_number": page_number},
                {"text": f"E-Way Bill Number: {eway_number}", "confidence": 0.97, "page_number": page_number},
                {"text": "Invoice Number: INV-DB-001", "confidence": 0.97, "page_number": page_number},
                {"text": "Supplier GSTIN: 33ABCDE1234F1Z5", "confidence": 0.97, "page_number": page_number},
                {"text": "Recipient GSTIN: 27PQRSX1234A1Z9", "confidence": 0.97, "page_number": page_number},
                {"text": "Valid Until: 28-11-2026", "confidence": 0.97, "page_number": page_number},
                {"text": "Part B", "confidence": 0.97, "page_number": page_number},
            ])
        page_lines.sort(key=lambda line: line["page_number"])

        with patch("main.extract_document_text", return_value=page_lines), patch(
            "main.extract_invoice_fields", return_value=valid_invoice()
        ) as extraction:
            response = self.client.post(
                "/api/invoice/upload",
                files={"file": ("six-pages.pdf", make_pdf_bytes(6), "application/pdf")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        analysis = response.json()["document_analysis"]
        self.assertEqual(
            [page["document_type"] for page in analysis["pages"]],
            ["tax_invoice", "eway_bill", "tax_invoice", "eway_bill", "tax_invoice", "eway_bill"],
        )
        self.assertEqual(analysis["extraction_page_numbers"], [3])
        self.assertEqual([item["eway_bill_number"] for item in analysis["supporting_documents"]], [
            "181000123456", "181000123457", "181000123458",
        ])
        self.assertTrue(all(line.get("page_number") == 3 for line in extraction.call_args.args[0]))

    def test_upload_keeps_ambiguous_invoice_candidate_for_manual_review(self):
        page_lines = [
            {"text": "E-Way Bill Number: 181000123456", "confidence": 0.72, "page_number": 1},
            {"text": "Invoice Number: INV-DB-001", "confidence": 0.72, "page_number": 1},
            {"text": "GSTIN: 33ABCDE1234F1Z5", "confidence": 0.72, "page_number": 1},
        ]
        with patch("main.extract_document_text", return_value=page_lines), patch(
            "main.extract_invoice_fields", return_value=valid_invoice()
        ) as extraction:
            response = self.client.post(
                "/api/invoice/upload",
                files={"file": ("ambiguous.png", make_image_bytes("PNG"), "image/png")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        page = response.json()["document_analysis"]["pages"][0]
        self.assertEqual(page["document_type"], "unknown_or_unreadable")
        self.assertEqual(page["candidate_type"], "tax_invoice")
        self.assertTrue(response.json()["document_analysis"]["review_required"])
        self.assertEqual({line["page_number"] for line in extraction.call_args.args[0]}, {1})

    def test_document_review_acknowledgement_is_added_to_the_audit_timeline(self):
        created = self.client.post("/api/invoices", json=valid_invoice()).json()
        response = self.client.post(
            f"/api/invoices/{created['id']}/document-review",
            json={
                "page_count": 3,
                "pages_reviewed": [1, 2, 3],
                "warning_count": 1,
                "conflict_fields": ["total_amount"],
                "primary_copy_group_id": "invoice-1-duplicate",
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        timeline = self.client.get(f"/api/invoices/{created['id']}/audit").json()
        review_events = [event for event in timeline if event["event_type"] == "document_reviewed"]
        self.assertEqual(len(review_events), 1)
        self.assertEqual(review_events[0]["details"]["pages_reviewed"], [1, 2, 3])

    def test_valid_png_jpg_and_jpeg_uploads_keep_the_image_response_contract(self):
        cases = [
            ("invoice.png", "PNG", "image/png"),
            ("invoice.jpg", "JPEG", "image/jpeg"),
            ("invoice.jpeg", "JPEG", "image/jpeg"),
        ]
        for filename, image_format, mime_type in cases:
            with self.subTest(filename=filename), patch(
                "invoice_upload.extract_text", return_value=[{"text": "Invoice OCR", "confidence": 0.99}]
            ), patch("main.extract_invoice_fields", return_value=valid_invoice()):
                response = self.client.post(
                    "/api/invoice/upload",
                    files={"file": (filename, make_image_bytes(image_format), mime_type)},
                )
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["filename"], filename)
            self.assertEqual(result["structured_invoice"]["invoice_number"], "INV-DB-001")
            self.assertIn("validation", result)
            self.assertIn("duplicate_check", result)
            self.assertEqual(response.headers["content-type"].split(";")[0], "application/json")

    def test_multi_page_pdf_processes_pages_in_order_and_extracts_once(self):
        ocr_paths = []

        def read_page(path):
            page_name = Path(path).name
            ocr_paths.append(page_name)
            return [
                {"text": "TAX INVOICE", "confidence": 0.98},
                {"text": f"OCR {page_name}", "confidence": 0.98},
            ]

        with patch("invoice_upload.extract_text", side_effect=read_page), patch(
            "main.extract_invoice_fields", return_value=valid_invoice()
        ) as extraction:
            response = self.client.post(
                "/api/invoice/upload",
                files={"file": ("multi-page.pdf", make_pdf_bytes(3), "application/pdf")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(ocr_paths, ["page-1.png", "page-2.png", "page-3.png"])
        self.assertEqual(extraction.call_count, 1)
        text = [line["text"] for line in response.json()["extracted_text"]]
        self.assertEqual(
            text,
            [
                "--- Page 1 ---",
                "TAX INVOICE",
                "OCR page-1.png",
                "--- Page 2 ---",
                "TAX INVOICE",
                "OCR page-2.png",
                "--- Page 3 ---",
                "TAX INVOICE",
                "OCR page-3.png",
            ],
        )
        self.assertTrue(all(not Path(path).exists() for path in ocr_paths))

    def test_single_page_pdf_uses_the_existing_structured_response(self):
        with patch("invoice_upload.extract_text", return_value=[{"text": "Page invoice text", "confidence": 0.97}]), patch(
            "main.extract_invoice_fields", return_value=valid_invoice()
        ) as extraction:
            response = self.client.post(
                "/api/invoice/upload",
                files={"file": ("single.pdf", make_pdf_bytes(1), "application/pdf")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["filename"], "single.pdf")
        self.assertEqual(result["structured_invoice"]["invoice_number"], "INV-DB-001")
        self.assertEqual(result["extracted_text"][1]["text"], "Page invoice text")
        self.assertEqual(extraction.call_count, 1)

    def test_corrupt_empty_password_protected_and_too_many_page_pdfs_are_rejected(self):
        corrupt = self.client.post(
            "/api/invoice/upload",
            files={"file": ("corrupt.pdf", b"%PDF-not-a-document", "application/pdf")},
        )
        self.assertEqual(corrupt.status_code, 422)
        self.assertIn("corrupted", corrupt.json()["detail"].lower())

        empty = self.client.post(
            "/api/invoice/upload",
            files={"file": ("empty.pdf", make_pdf_bytes(0), "application/pdf")},
        )
        self.assertEqual(empty.status_code, 422)
        self.assertIn("no pages", empty.json()["detail"].lower())

        with patch("invoice_upload.pdfium.PdfDocument", side_effect=pdfium.PdfiumError("Incorrect password")):
            protected = self.client.post(
                "/api/invoice/upload",
                files={"file": ("protected.pdf", b"%PDF-1.7 protected", "application/pdf")},
            )
        self.assertEqual(protected.status_code, 422)
        self.assertIn("password-protected", protected.json()["detail"].lower())

        too_many = self.client.post(
            "/api/invoice/upload",
            files={"file": ("too-many.pdf", make_pdf_bytes(21), "application/pdf")},
        )
        self.assertEqual(too_many.status_code, 422)
        self.assertIn("limit is 20 pages", too_many.json()["detail"].lower())

    def test_upload_size_type_mime_and_image_validation(self):
        oversize = self.client.post(
            "/api/invoice/upload",
            files={"file": ("large.pdf", b"%PDF-" + (b"x" * (20 * 1024 * 1024)), "application/pdf")},
        )
        self.assertEqual(oversize.status_code, 413)
        self.assertIn("20 mb", oversize.json()["detail"].lower())

        unsupported = self.client.post(
            "/api/invoice/upload",
            files={"file": ("invoice.txt", b"invoice", "text/plain")},
        )
        self.assertEqual(unsupported.status_code, 422)
        self.assertIn("unsupported file type", unsupported.json()["detail"].lower())

        invalid_mime = self.client.post(
            "/api/invoice/upload",
            files={"file": ("invoice.png", make_image_bytes("PNG"), "application/pdf")},
        )
        self.assertEqual(invalid_mime.status_code, 422)
        self.assertIn("mime type", invalid_mime.json()["detail"].lower())

        invalid_image = self.client.post(
            "/api/invoice/upload",
            files={"file": ("broken.png", b"\x89PNG\r\n\x1a\nnot an image", "image/png")},
        )
        self.assertEqual(invalid_image.status_code, 422)
        self.assertIn("damaged or unreadable", invalid_image.json()["detail"].lower())

    def test_ocr_and_field_extraction_failures_return_safe_useful_errors(self):
        valid_png = make_image_bytes("PNG")
        with patch("invoice_upload.extract_text", side_effect=RuntimeError("/private/tmp/path and details")):
            ocr_error = self.client.post(
                "/api/invoice/upload",
                files={"file": ("invoice.png", valid_png, "image/png")},
            )
        self.assertEqual(ocr_error.status_code, 422)
        self.assertIn("ocr could not process", ocr_error.json()["detail"].lower())
        self.assertNotIn("/private", ocr_error.json()["detail"])

        with patch("invoice_upload.extract_text", return_value=[{"text": "invoice"}]), patch(
            "main.extract_invoice_fields", side_effect=RuntimeError("internal extraction details")
        ):
            extraction_error = self.client.post(
                "/api/invoice/upload",
                files={"file": ("invoice.png", valid_png, "image/png")},
            )
        self.assertEqual(extraction_error.status_code, 503)
        self.assertIn("extraction service", extraction_error.json()["detail"].lower())
        self.assertNotIn("internal extraction details", extraction_error.json()["detail"])

        with patch("invoice_upload.extract_text", return_value=[]):
            unreadable = self.client.post(
                "/api/invoice/upload",
                files={"file": ("invoice.png", valid_png, "image/png")},
            )
        self.assertEqual(unreadable.status_code, 422)
        self.assertIn("no readable text", unreadable.json()["detail"].lower())

    def test_invoice_update_rechecks_duplicate_identity(self):
        first = self.client.post("/api/invoices", json=valid_invoice()).json()
        second = self.client.post(
            "/api/invoices",
            json=valid_invoice(invoice_number="INV-DB-002"),
        ).json()
        updated = self.client.put(
            f"/api/invoices/{second['id']}",
            json={"invoice_number": first["invoice_number"]},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["duplicate_status"], "confirmed_duplicate")
        events = self.client.get(f"/api/invoices/{second['id']}/audit").json()
        self.assertIn("duplicate_detected", [event["event_type"] for event in events])

    def test_possible_duplicate_review_and_submission(self):
        first = self.client.post("/api/invoices", json=valid_invoice(vendor_gstin=None)).json()
        possible = self.client.post("/api/invoices", json=valid_invoice(vendor_gstin=None)).json()
        data = valid_invoice(vendor_gstin=None)
        data.pop("source_filename")

        blocked = self.client.post(
            "/api/invoice/submit",
            json=data,
            headers={"X-Invoice-ID": str(possible["id"])},
        )
        self.assertEqual(blocked.status_code, 409)

        reviewed = self.client.post(
            f"/api/invoices/{possible['id']}/duplicate-review",
            json={"decision": "not_duplicate", "reason": "Separate supplier document; verified by finance."},
        )
        self.assertEqual(reviewed.status_code, 200)
        self.assertEqual(reviewed.json()["duplicate_review_decision"], "not_duplicate")
        self.assertEqual(reviewed.json()["duplicate_reviewed_candidate_ids"], [first["id"]])

        submitted = self.client.post(
            "/api/invoice/submit",
            json=data,
            headers={"X-Invoice-ID": str(possible["id"])},
        )
        self.assertEqual(submitted.status_code, 200)
        event_types = [event["event_type"] for event in self.client.get(
            f"/api/invoices/{possible['id']}/audit"
        ).json()]
        self.assertIn("duplicate_reviewed", event_types)
        self.assertIn("finance_submission_attempted", event_types)
        self.assertIn("finance_submission_succeeded", event_types)

    def test_possible_duplicate_review_expires_when_match_evidence_changes(self):
        candidate = self.client.post("/api/invoices", json=valid_invoice(vendor_gstin=None)).json()
        reviewed_invoice = self.client.post(
            "/api/invoices", json=valid_invoice(vendor_gstin=None)
        ).json()
        review = self.client.post(
            f"/api/invoices/{reviewed_invoice['id']}/duplicate-review",
            json={"decision": "not_duplicate", "reason": "Checked against original source document."},
        )
        self.assertEqual(review.status_code, 200)

        changed_candidate = self.client.put(
            f"/api/invoices/{candidate['id']}",
            json={"vendor_gstin": "27ABCDE1234F1Z5"},
        )
        self.assertEqual(changed_candidate.status_code, 200)
        self.assertEqual(changed_candidate.json()["duplicate_status"], "possible_duplicate")

        finance_data = valid_invoice(vendor_gstin=None)
        finance_data.pop("source_filename")
        blocked = self.client.post(
            "/api/invoice/submit",
            json=finance_data,
            headers={"X-Invoice-ID": str(reviewed_invoice["id"])},
        )
        self.assertEqual(blocked.status_code, 409)
        refreshed = self.client.get(f"/api/invoices/{reviewed_invoice['id']}").json()
        self.assertIsNone(refreshed["duplicate_review_decision"])

    def test_confirmed_duplicate_is_blocked_and_failure_is_audited(self):
        self.client.post("/api/invoices", json=valid_invoice())
        duplicate = self.client.post("/api/invoices", json=valid_invoice()).json()
        data = valid_invoice()
        data.pop("source_filename")
        with patch("main.perform_finance_submission") as finance_call:
            response = self.client.post(
                "/api/invoice/submit",
                json=data,
                headers={"X-Invoice-ID": str(duplicate["id"])},
            )
        self.assertEqual(response.status_code, 409)
        finance_call.assert_not_called()
        events = self.client.get(f"/api/invoices/{duplicate['id']}/audit").json()
        self.assertIn("finance_submission_attempted", [event["event_type"] for event in events])
        failed = next(event for event in events if event["event_type"] == "finance_submission_failed")
        self.assertIn("Confirmed duplicate", failed["description"])

    def test_submission_without_invoice_id_cannot_bypass_duplicate_check(self):
        self.client.post("/api/invoices", json=valid_invoice())
        altered = valid_invoice(subtotal=1001, total_amount=1181)
        altered.pop("source_filename")
        response = self.client.post("/api/invoice/submit", json=altered)
        self.assertEqual(response.status_code, 409)
        self.assertIn("Confirmed duplicate", response.json()["detail"])
        invoices = self.client.get("/api/invoices", params={"q": "INV-DB-001"}).json()["items"]
        self.assertEqual(len(invoices), 2)
        auto_associated = max(invoices, key=lambda item: item["id"])
        events = self.client.get(f"/api/invoices/{auto_associated['id']}/audit").json()
        self.assertIn("finance_submission_attempted", [event["event_type"] for event in events])

    def test_audit_api_records_field_deltas_and_missing_invoice(self):
        created = self.client.post("/api/invoices", json=valid_invoice()).json()
        updated = self.client.put(
            f"/api/invoices/{created['id']}",
            json={"vendor_name": "Northwind Hardware"},
        )
        self.assertEqual(updated.status_code, 200)
        events = self.client.get(f"/api/invoices/{created['id']}/audit")
        self.assertEqual(events.status_code, 200)
        event_rows = events.json()
        self.assertEqual([event["id"] for event in event_rows], sorted(event["id"] for event in event_rows))
        self.assertEqual(
            [event["timestamp"] for event in event_rows],
            sorted(event["timestamp"] for event in event_rows),
        )
        event_types = [event["event_type"] for event in event_rows]
        self.assertIn("invoice_created", event_types)
        self.assertIn("validation_completed", event_types)
        self.assertIn("invoice_updated", event_types)
        update_event = next(event for event in event_rows if event["event_type"] == "invoice_updated")
        self.assertEqual(
            update_event["details"]["changed_fields"]["vendor_name"],
            {"old": "Northwind Supplies", "new": "Northwind Hardware"},
        )
        self.assertEqual(self.client.get("/api/invoices/99999/audit").status_code, 404)

    def test_finance_compatibility_without_invoice_id_and_failed_submission_audit(self):
        data = valid_invoice()
        data.pop("source_filename")
        response = self.client.post("/api/invoice/submit", json=data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.json()),
            {"submission_id", "status", "message", "invoice_number"},
        )
        record = self.client.get("/api/invoices", params={"q": "INV-DB-001"}).json()["items"][0]
        self.assertEqual(record["submission_status"], "submitted")

        second_data = valid_invoice(invoice_number="INV-DB-002", vendor_name="Fabrikam Parts")
        second_data.pop("source_filename")
        second = self.client.post("/api/invoices", json={"source_filename": None, **second_data}).json()
        with patch("main.perform_finance_submission", side_effect=RuntimeError("finance unavailable")):
            failed = self.client.post(
                "/api/invoice/submit",
                json=second_data,
                headers={"X-Invoice-ID": str(second["id"])},
            )
        self.assertEqual(failed.status_code, 502)
        second_events = self.client.get(f"/api/invoices/{second['id']}/audit").json()
        self.assertIn("finance_submission_failed", [event["event_type"] for event in second_events])

    def test_finance_attempt_is_committed_before_mock_finance_call(self):
        created = self.client.post("/api/invoices", json=valid_invoice()).json()
        finance_data = valid_invoice()
        finance_data.pop("source_filename")
        actual_finance = main_module.perform_finance_submission

        def inspect_attempt_before_call(values):
            with SessionLocal() as session:
                event_types = [
                    event.event_type
                    for event in session.query(InvoiceAuditEvent)
                    .filter(InvoiceAuditEvent.invoice_id == created["id"])
                    .order_by(InvoiceAuditEvent.id.asc())
                    .all()
                ]
            self.assertIn("finance_submission_attempted", event_types)
            self.assertNotIn("finance_submission_succeeded", event_types)
            return actual_finance(values)

        with patch("main.perform_finance_submission", side_effect=inspect_attempt_before_call):
            response = self.client.post(
                "/api/invoice/submit",
                json=finance_data,
                headers={"X-Invoice-ID": str(created["id"])},
            )
        self.assertEqual(response.status_code, 200)

    def test_concurrent_submission_claim_prevents_double_submit(self):
        created = self.client.post("/api/invoices", json=valid_invoice()).json()
        data = valid_invoice()
        data.pop("source_filename")
        request_started = Event()
        release_finance = Event()
        actual_finance = main_module.perform_finance_submission

        def delayed_finance(invoice_data):
            request_started.set()
            if not release_finance.wait(timeout=5):
                raise RuntimeError("test finance gate timed out")
            return actual_finance(invoice_data)

        with patch("main.perform_finance_submission", side_effect=delayed_finance):
            with ThreadPoolExecutor(max_workers=1) as executor:
                first_future = executor.submit(
                    self.client.post,
                    "/api/invoice/submit",
                    json=data,
                    headers={"X-Invoice-ID": str(created["id"])},
                )
                self.assertTrue(request_started.wait(timeout=3))
                update_during_submission = self.client.put(
                    f"/api/invoices/{created['id']}",
                    json={"vendor_name": "Changed During Submission"},
                )
                second = self.client.post(
                    "/api/invoice/submit",
                    json=data,
                    headers={"X-Invoice-ID": str(created["id"])},
                )
                release_finance.set()
                first = first_future.result(timeout=5)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(update_during_submission.status_code, 409)
        saved = self.client.get(f"/api/invoices/{created['id']}").json()
        self.assertEqual(saved["vendor_name"], "Northwind Supplies")

    def test_concurrent_matching_legacy_submissions_share_one_invoice_claim(self):
        data = valid_invoice()
        data.pop("source_filename")
        request_started = Event()
        release_finance = Event()
        actual_finance = main_module.perform_finance_submission

        def delayed_finance(invoice_data):
            request_started.set()
            if not release_finance.wait(timeout=5):
                raise RuntimeError("test finance gate timed out")
            return actual_finance(invoice_data)

        with patch("main.perform_finance_submission", side_effect=delayed_finance):
            with ThreadPoolExecutor(max_workers=1) as executor:
                first_future = executor.submit(
                    self.client.post,
                    "/api/invoice/submit",
                    json=data,
                )
                self.assertTrue(request_started.wait(timeout=3))
                second = self.client.post("/api/invoice/submit", json=data)
                release_finance.set()
                first = first_future.result(timeout=5)

        statuses = sorted([first.status_code, second.status_code])
        self.assertEqual(statuses, [200, 409])
        self.assertEqual(self.client.get("/api/invoices").json()["total"], 1)

    def test_init_db_migrates_legacy_invoice_table(self):
        legacy_path = Path(_TEST_DIRECTORY.name) / "legacy-invoices.db"
        legacy_engine = create_engine(f"sqlite:///{legacy_path}")
        with legacy_engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.exec_driver_sql(
                """CREATE TABLE invoices (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_filename VARCHAR(255), invoice_number VARCHAR(255),
                    invoice_date VARCHAR(10), vendor_name VARCHAR(255),
                    vendor_gstin VARCHAR(32), customer_name VARCHAR(255),
                    subtotal NUMERIC(14, 2), cgst NUMERIC(14, 2),
                    sgst NUMERIC(14, 2), igst NUMERIC(14, 2),
                    total_amount NUMERIC(14, 2), validation_status VARCHAR(20) NOT NULL,
                    validation_issues JSON NOT NULL, submission_status VARCHAR(20) NOT NULL,
                    submission_id VARCHAR(32), created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL, UNIQUE (submission_id)
                )"""
            )
            connection.exec_driver_sql(
                """INSERT INTO invoices (
                    id, invoice_number, vendor_name, vendor_gstin,
                    validation_status, validation_issues, submission_status,
                    created_at, updated_at
                ) VALUES (
                    7, ' inv-old-007 ', ' Northwind Supplies ', '33ABCDE1234F1Z5',
                    'valid', '[]', 'not_submitted', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )"""
            )

        init_db(legacy_engine)
        init_db(legacy_engine)
        columns = {column["name"] for column in inspect(legacy_engine).get_columns("invoices")}
        self.assertIn("idempotency_key", columns)
        self.assertIn("submission_message", columns)
        self.assertIn("invoice_number_normalized", columns)
        self.assertIn("archived_at", columns)
        with legacy_engine.connect() as connection:
            migrated = connection.exec_driver_sql(
                "SELECT invoice_number_normalized, vendor_name_normalized, "
                "vendor_gstin_normalized, duplicate_status FROM invoices WHERE id = 7"
            ).one()
            self.assertEqual(migrated, ("INV-OLD-007", "northwind supplies", "33ABCDE1234F1Z5", "no_duplicate"))
            self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM invoices").scalar_one(), 1)
            self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM schema_migrations").scalar_one(), 7)
            self.assertIn("financial_integrity", columns)
            self.assertIn("document_storage_key", columns)
        unique_indexes = [
            index for index in inspect(legacy_engine).get_indexes("invoices")
            if index.get("unique")
        ]
        self.assertTrue(any(index["column_names"] == ["idempotency_key"] for index in unique_indexes))
        invoice_index_names = {index["name"] for index in inspect(legacy_engine).get_indexes("invoices")}
        self.assertIn("ix_invoices_invoice_number_compact", invoice_index_names)
        self.assertIn("ix_invoices_normalized_number_vendor_gstin", invoice_index_names)
        audit_index_names = {
            index["name"] for index in inspect(legacy_engine).get_indexes("invoice_audit_events")
        }
        self.assertIn("ix_invoice_audit_invoice_timestamp", audit_index_names)
        legacy_engine.dispose()

    def test_invalid_invoice_is_saved_and_revalidated_on_update(self):
        response = self.client.post("/api/invoices", json=valid_invoice(total_amount=1200))
        self.assertEqual(response.status_code, 201)
        record = response.json()
        self.assertEqual(record["validation_status"], "needs_review")
        self.assertTrue(any("total" in issue.lower() for issue in record["validation_issues"]))

        corrected = self.client.put(
            f"/api/invoices/{record['id']}",
            json={"total_amount": 1180},
        )
        self.assertEqual(corrected.status_code, 200)
        self.assertEqual(corrected.json()["validation_status"], "valid")
        self.assertEqual(corrected.json()["validation_issues"], [])

    def test_finance_submission_updates_database_and_survives_reconnect(self):
        created = self.client.post("/api/invoices", json=valid_invoice()).json()
        finance_data = valid_invoice()
        finance_data.pop("source_filename")
        submission = self.client.post(
            "/api/invoice/submit",
            json=finance_data,
            headers={"X-Invoice-ID": str(created["id"])},
        )
        self.assertEqual(submission.status_code, 200)
        submission_data = submission.json()
        self.assertEqual(submission_data["status"], "submitted")
        self.assertTrue(submission_data["submission_id"].startswith("FIN-"))

        self.assertEqual(
            self.client.post(
                "/api/invoice/submit",
                json=finance_data,
                headers={"X-Invoice-ID": str(created["id"])},
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.put(f"/api/invoices/{created['id']}", json={"vendor_name": "Changed"}).status_code,
            409,
        )

        engine.dispose()
        restarted_engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
        RestartedSession = sessionmaker(bind=restarted_engine)
        with RestartedSession() as session:
            persisted = session.get(InvoiceRecord, created["id"])
            self.assertIsNotNone(persisted)
            self.assertEqual(persisted.submission_status, "submitted")
            self.assertEqual(persisted.submission_id, submission_data["submission_id"])
            self.assertEqual(persisted.submission_message, submission_data["message"])
        restarted_engine.dispose()

        stats = self.client.get("/api/invoices/stats").json()
        self.assertEqual(stats["total_invoices"], 1)
        self.assertEqual(stats["submitted"], 1)


if __name__ == "__main__":
    unittest.main()
