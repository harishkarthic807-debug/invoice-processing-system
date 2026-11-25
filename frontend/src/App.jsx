
import { useState } from "react";
import axios from "axios";
import "./App.css";

function App() {
  const [file, setFile] = useState(null);
  const [loading, setLoading] = useState(false);
  const [invoice, setInvoice] = useState(null);
  const [error, setError] = useState("");

  const handleUpload = async () => {
    if (!file) {
      setError("Please select an invoice image.");
      return;
    }

    setLoading(true);
    setError("");
    setInvoice(null);

    const formData = new FormData();
    formData.append("file", file);

    try {
      const response = await axios.post(
        "http://127.0.0.1:8000/api/invoice/upload",
        formData
      );

      setInvoice(response.data);
    } catch (err) {
      setError(
        err.response?.data?.detail ||
          "Invoice processing failed. Please try again."
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="app">
      <header className="header">
        <h1>Invoice Processing System</h1>
        <p>Upload, extract, and validate invoice details</p>
      </header>

      <main className="container">
        <section className="upload-card">
          <h2>Upload Invoice</h2>

          <input
            type="file"
            accept=".png,.jpg,.jpeg"
            onChange={(event) => {
              setFile(event.target.files[0]);
              setError("");
            }}
          />

          <button onClick={handleUpload} disabled={loading}>
            {loading ? "Processing..." : "Upload and Process"}
          </button>

          {error && <p className="error">{error}</p>}
        </section>

        {invoice && (
          <section className="result-card">
            <h2>Extracted Invoice Details</h2>

            <p>
              <strong>Invoice Number:</strong>{" "}
              {invoice.structured_invoice.invoice_number || "Not found"}
            </p>

            <p>
              <strong>Invoice Date:</strong>{" "}
              {invoice.structured_invoice.invoice_date || "Not found"}
            </p>

            <p>
              <strong>Vendor:</strong>{" "}
              {invoice.structured_invoice.vendor_name || "Not found"}
            </p>

            <p>
              <strong>GSTIN:</strong>{" "}
              {invoice.structured_invoice.vendor_gstin || "Not found"}
            </p>

            <p>
              <strong>Customer:</strong>{" "}
              {invoice.structured_invoice.customer_name || "Not found"}
            </p>

            <p>
              <strong>Subtotal:</strong>{" "}
              {invoice.structured_invoice.subtotal ?? "Not found"}
            </p>

            <p>
              <strong>CGST:</strong>{" "}
              {invoice.structured_invoice.cgst ?? "Not found"}
            </p>

            <p>
              <strong>SGST:</strong>{" "}
              {invoice.structured_invoice.sgst ?? "Not found"}
            </p>

            <p>
              <strong>IGST:</strong>{" "}
              {invoice.structured_invoice.igst ?? "Not found"}
            </p>

            <p>
              <strong>Total Amount:</strong>{" "}
              {invoice.structured_invoice.total_amount ?? "Not found"}
            </p>

            <h3>Validation</h3>

            <p>
              {invoice.validation.is_valid
                ? "Invoice passed the current validation checks."
                : "Invoice needs review."}
            </p>

            {invoice.validation.issues.length > 0 && (
              <ul>
                {invoice.validation.issues.map((issue, index) => (
                  <li key={index}>{issue}</li>
                ))}
              </ul>
            )}
          </section>
        )}
      </main>
    </div>
  );
}

export default App;
