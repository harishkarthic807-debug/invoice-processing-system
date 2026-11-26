import os
import sys
import tempfile
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch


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
            session.query(InvoiceAuditEvent).delete()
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

    def test_ocr_upload_returns_duplicate_evidence(self):
        self.client.post("/api/invoices", json=valid_invoice())
        with tempfile.TemporaryDirectory(prefix="invoice-ocr-upload-") as upload_directory:
            with patch("main.UPLOAD_DIR", upload_directory), patch(
                "main.extract_text", return_value=[{"text": "test"}]
            ), patch("main.extract_invoice_fields", return_value=valid_invoice()):
                response = self.client.post(
                    "/api/invoice/upload",
                    files={"file": ("duplicate.jpg", b"image bytes", "image/jpeg")},
                )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["duplicate_check"]["classification"], "confirmed_duplicate")
        self.assertEqual(response.json()["duplicate_check"]["matches"][0]["invoice_number"], "INV-DB-001")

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
        with legacy_engine.connect() as connection:
            migrated = connection.exec_driver_sql(
                "SELECT invoice_number_normalized, vendor_name_normalized, "
                "vendor_gstin_normalized, duplicate_status FROM invoices WHERE id = 7"
            ).one()
            self.assertEqual(migrated, ("INV-OLD-007", "northwind supplies", "33ABCDE1234F1Z5", "no_duplicate"))
            self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM invoices").scalar_one(), 1)
            self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM schema_migrations").scalar_one(), 2)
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
