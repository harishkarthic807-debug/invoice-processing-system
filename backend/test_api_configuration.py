import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ApiConfigurationTests(unittest.TestCase):
    def test_production_api_is_available_without_authentication(self):
        with tempfile.TemporaryDirectory(prefix="invoice-api-config-tests-") as directory:
            environment = os.environ.copy()
            environment.update({
                "APP_ENV": "production",
                "CORS_ORIGINS": "https://frontend.example",
                "INVOICE_DATABASE_URL": f"sqlite:///{Path(directory) / 'api-test.db'}",
                "INVOICE_STORAGE_BACKEND": "local",
                "INVOICE_DOCUMENT_STORAGE_PATH": str(Path(directory) / "documents"),
                "OLLAMA_BASE_URL": "http://127.0.0.1:11434",
                "OLLAMA_MODEL": "qwen2.5:3b",
            })
            script = """
import sys
import types

ocr_stub = types.ModuleType("ocr_service")
ocr_stub.extract_text = lambda _file_path: []
sys.modules["ocr_service"] = ocr_stub

from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
import main
from database import init_db

assert main.APP_ENV == "production"
cors = next(item for item in main.app.user_middleware if item.cls is CORSMiddleware)
assert cors.kwargs["allow_origins"] == ["https://frontend.example"]
assert cors.kwargs["allow_credentials"] is False
assert not any(route.path.startswith("/api/auth/") for route in main.app.routes)

init_db()
with TestClient(
    main.app,
    base_url="https://testserver",
    headers={"Origin": "https://frontend.example"},
) as client:
    for docs_path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(docs_path).status_code == 404, docs_path

    listing = client.get("/api/invoices")
    assert listing.status_code == 200, listing.text
    assert listing.headers["access-control-allow-origin"] == "https://frontend.example"
    assert "access-control-allow-credentials" not in listing.headers

    created = client.post(
        "/api/invoices",
        json={
            "invoice_number": "INV-OPEN-API-001",
            "invoice_date": "2026-12-01",
            "vendor_name": "Example Supplies",
            "customer_name": "Example Buyer",
            "subtotal": 100,
            "cgst": 9,
            "sgst": 9,
            "total_amount": 118,
        },
    )
    assert created.status_code == 201, created.text
    assert "set-cookie" not in created.headers

    invoice_id = created.json()["id"]
    viewed = client.get(f"/api/invoices/{invoice_id}")
    assert viewed.status_code == 200, viewed.text
    updated = client.put(
        f"/api/invoices/{invoice_id}",
        json={"vendor_name": "Updated without login"},
    )
    assert updated.status_code == 200, updated.text
    assert client.delete(f"/api/invoices/{invoice_id}").status_code == 204
    assert client.get(f"/api/invoices/{invoice_id}").status_code == 404

    assert client.post("/api/auth/login").status_code == 404
    assert client.get("/api/auth/session").status_code == 404
    assert client.post("/api/auth/logout").status_code == 404
"""
            result = subprocess.run(
                [sys.executable, "-c", script],
                cwd=Path(__file__).resolve().parent,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
