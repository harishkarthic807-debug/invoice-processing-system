import os
import sys
import tempfile
import types
import unittest
from pathlib import Path


_TEST_DIRECTORY = tempfile.TemporaryDirectory(prefix="invoice-history-tests-")
os.environ["INVOICE_DATABASE_URL"] = f"sqlite:///{Path(_TEST_DIRECTORY.name) / 'invoices-test.db'}"

# API persistence tests do not need to initialize the OCR engine.
_ocr_stub = types.ModuleType("ocr_service")
_ocr_stub.extract_text = lambda _file_path: []
sys.modules["ocr_service"] = _ocr_stub

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from database import DATABASE_URL, SessionLocal, engine, init_db
from main import app
from models import InvoiceRecord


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


class InvoicePersistenceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        init_db()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        engine.dispose()
        _TEST_DIRECTORY.cleanup()

    def setUp(self):
        with SessionLocal() as session:
            session.query(InvoiceRecord).delete()
            session.commit()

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

    def test_init_db_migrates_legacy_invoice_table(self):
        legacy_path = Path(_TEST_DIRECTORY.name) / "legacy-invoices.db"
        legacy_engine = create_engine(f"sqlite:///{legacy_path}")
        with legacy_engine.begin() as connection:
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

        init_db(legacy_engine)
        columns = {column["name"] for column in inspect(legacy_engine).get_columns("invoices")}
        self.assertIn("idempotency_key", columns)
        self.assertIn("submission_message", columns)
        unique_indexes = [
            index for index in inspect(legacy_engine).get_indexes("invoices")
            if index.get("unique")
        ]
        self.assertTrue(any(index["column_names"] == ["idempotency_key"] for index in unique_indexes))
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
