import { useRef, useState } from "react";
import axios from "axios";
import "./App.css";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

const emptyInvoice = {
  invoiceNumber: "",
  invoiceDate: "",
  vendorName: "",
  vendorGstin: "",
  customerName: "",
  subtotal: "",
  cgst: "",
  sgst: "",
  igst: "",
  totalAmount: "",
};

const invoiceFields = [
  { name: "invoiceNumber", label: "Invoice number", type: "text", required: true },
  { name: "invoiceDate", label: "Invoice date", type: "date", required: true },
  { name: "vendorName", label: "Vendor name", type: "text", required: true },
  { name: "vendorGstin", label: "Vendor GSTIN", type: "text" },
  { name: "customerName", label: "Customer name", type: "text", required: true },
  { name: "subtotal", label: "Subtotal", type: "number", required: true },
  { name: "cgst", label: "CGST", type: "number", required: true },
  { name: "sgst", label: "SGST", type: "number", required: true },
  { name: "igst", label: "IGST (optional)", type: "number" },
  { name: "totalAmount", label: "Total amount", type: "number", required: true },
];

const numericFields = ["subtotal", "cgst", "sgst", "totalAmount"];
const optionalNumericFields = ["igst"];
const gstinPattern = /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/;

function isValidIsoDate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

function validateInvoice(values) {
  const errors = [];

  for (const field of invoiceFields.filter(({ required }) => required)) {
    if (String(values[field.name] ?? "").trim() === "") {
      errors.push(`${field.label} is required.`);
    }
  }

  if (String(values.invoiceDate).trim() && !isValidIsoDate(values.invoiceDate)) {
    errors.push("Invoice date must be a valid date in YYYY-MM-DD format.");
  }

  const gstin = String(values.vendorGstin ?? "").trim();
  if (gstin && !gstinPattern.test(gstin.toUpperCase())) {
    errors.push("Vendor GSTIN format is invalid.");
  }

  const amounts = {};
  for (const field of numericFields) {
    const rawValue = String(values[field] ?? "").trim();
    if (!rawValue) continue;

    const amount = Number(rawValue);
    if (!Number.isFinite(amount)) {
      errors.push(`${invoiceFields.find((item) => item.name === field).label} must be a number.`);
    } else if (amount < 0) {
      errors.push(`${invoiceFields.find((item) => item.name === field).label} cannot be negative.`);
    } else {
      amounts[field] = amount;
    }
  }

  for (const field of optionalNumericFields) {
    const rawValue = String(values[field] ?? "").trim();
    if (!rawValue) {
      amounts[field] = 0;
      continue;
    }

    const amount = Number(rawValue);
    if (!Number.isFinite(amount)) {
      errors.push("IGST must be a number.");
    } else if (amount < 0) {
      errors.push("IGST cannot be negative.");
    } else {
      amounts[field] = amount;
    }
  }

  const allAmountsValid = [...numericFields, ...optionalNumericFields].every(
    (field) => amounts[field] !== undefined,
  );
  if (allAmountsValid) {
    const expectedTotal = amounts.subtotal + amounts.cgst + amounts.sgst + amounts.igst;
    if (Math.abs(expectedTotal - amounts.totalAmount) > 0.01) {
      errors.push("Total amount must equal subtotal plus CGST, SGST, and IGST.");
    }
  }

  return errors;
}

function getApiErrorMessage(error) {
  const detail = error.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (detail?.issues) return `${detail.message || "Request failed"}: ${detail.issues.join("; ")}`;
  if (detail?.message) return detail.message;
  return error.message || "The request failed. Please try again.";
}

function toFinancePayload(values) {
  return {
    invoice_number: values.invoiceNumber.trim(),
    invoice_date: values.invoiceDate,
    vendor_name: values.vendorName.trim(),
    vendor_gstin: values.vendorGstin.trim() || null,
    customer_name: values.customerName.trim(),
    subtotal: Number(values.subtotal),
    cgst: Number(values.cgst),
    sgst: Number(values.sgst),
    igst: String(values.igst).trim() === "" ? null : Number(values.igst),
    total_amount: Number(values.totalAmount),
  };
}

function App() {
  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [invoice, setInvoice] = useState(null);
  const [uploadError, setUploadError] = useState("");
  const [editedInvoice, setEditedInvoice] = useState(emptyInvoice);
  const [savedInvoice, setSavedInvoice] = useState(null);
  const [readyToSubmit, setReadyToSubmit] = useState(false);
  const [validationErrors, setValidationErrors] = useState([]);
  const [submitting, setSubmitting] = useState(false);
  const [submissionResult, setSubmissionResult] = useState(null);
  const [submissionError, setSubmissionError] = useState("");
  const submissionInProgress = useRef(false);

  const handleFileChange = (event) => {
    setFile(event.target.files?.[0] || null);
    setInvoice(null);
    setEditedInvoice(emptyInvoice);
    setSavedInvoice(null);
    setReadyToSubmit(false);
    setValidationErrors([]);
    setUploadError("");
    setSubmissionResult(null);
    setSubmissionError("");
  };

  const handleInputChange = (event) => {
    const { name, value } = event.target;
    setEditedInvoice((current) => ({ ...current, [name]: value }));
    setSavedInvoice(null);
    setReadyToSubmit(false);
    setValidationErrors([]);
    setSubmissionResult(null);
    setSubmissionError("");
  };

  const handleUpload = async () => {
    if (!file) {
      setUploadError("Choose a PNG or JPG invoice image first.");
      return;
    }

    setUploading(true);
    setUploadError("");
    setInvoice(null);
    setSavedInvoice(null);
    setReadyToSubmit(false);
    setValidationErrors([]);
    setSubmissionResult(null);
    setSubmissionError("");

    const formData = new FormData();
    formData.append("file", file);

    try {
      const response = await axios.post(`${API_BASE_URL}/api/invoice/upload`, formData);
      const structured = response.data?.structured_invoice;
      if (!structured) {
        throw new Error("The server did not return structured invoice data.");
      }

      setInvoice(response.data);
      setEditedInvoice({
        invoiceNumber: structured.invoice_number ?? "",
        invoiceDate: structured.invoice_date ?? "",
        vendorName: structured.vendor_name ?? "",
        vendorGstin: structured.vendor_gstin ?? "",
        customerName: structured.customer_name ?? "",
        subtotal: structured.subtotal == null ? "" : String(structured.subtotal),
        cgst: structured.cgst == null ? "" : String(structured.cgst),
        sgst: structured.sgst == null ? "" : String(structured.sgst),
        igst: structured.igst == null ? "" : String(structured.igst),
        totalAmount: structured.total_amount == null ? "" : String(structured.total_amount),
      });
    } catch (error) {
      setUploadError(getApiErrorMessage(error));
    } finally {
      setUploading(false);
    }
  };

  const handleSaveChanges = () => {
    const errors = validateInvoice(editedInvoice);
    setValidationErrors(errors);
    setReadyToSubmit(errors.length === 0);
    setSavedInvoice(errors.length === 0 ? { ...editedInvoice } : null);
    setSubmissionResult(null);
    setSubmissionError("");
  };

  const handleSubmitToFinance = async () => {
    if (submissionInProgress.current || submitting) return;
    if (!readyToSubmit) {
      setSubmissionError("Save and validate the current invoice changes before submitting.");
      return;
    }

    const errors = validateInvoice(savedInvoice || editedInvoice);
    if (errors.length > 0) {
      setReadyToSubmit(false);
      setValidationErrors(errors);
      setSubmissionError("Review the validation errors before submitting.");
      return;
    }

    submissionInProgress.current = true;
    setSubmitting(true);
    setSubmissionResult(null);
    setSubmissionError("");

    try {
      const response = await axios.post(
        `${API_BASE_URL}/api/invoice/submit`,
        toFinancePayload(savedInvoice || editedInvoice),
      );
      setSubmissionResult(response.data);
    } catch (error) {
      setSubmissionError(getApiErrorMessage(error));
    } finally {
      submissionInProgress.current = false;
      setSubmitting(false);
    }
  };

  const extractionValidation = invoice?.validation;

  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="header-content">
          <span className="eyebrow">Accounts payable workflow</span>
          <h1>Invoice processing</h1>
          <p>Extract invoice details, review the fields, and send the corrected data to finance.</p>
        </div>
      </header>

      <main className="page-content">
        <section className="card upload-card" aria-labelledby="upload-heading">
          <div className="section-heading">
            <div>
              <span className="step-label">Step 1</span>
              <h2 id="upload-heading">Upload an invoice</h2>
              <p>Choose a PNG or JPG image to extract the invoice details.</p>
            </div>
          </div>
          <div className="upload-controls">
            <label className="file-picker">
              <span>{file ? file.name : "Choose invoice image"}</span>
              <input type="file" accept=".png,.jpg,.jpeg,image/png,image/jpeg" onChange={handleFileChange} disabled={uploading} />
            </label>
            <button className="button button-primary" onClick={handleUpload} disabled={uploading || !file}>
              {uploading && <span className="spinner" aria-hidden="true" />}
              {uploading ? "Processing invoice…" : "Upload and process"}
            </button>
          </div>
          {uploadError && <p className="message message-error" role="alert">{uploadError}</p>}
        </section>

        {invoice && (
          <>
            <section className="card invoice-card" aria-labelledby="details-heading">
              <div className="section-heading details-heading">
                <div>
                  <span className="step-label">Step 2</span>
                  <h2 id="details-heading">Review invoice details</h2>
                  <p>Correct any extraction errors, then save to validate this version.</p>
                </div>
                <span className={`status-pill ${readyToSubmit ? "status-ready" : "status-pending"}`}>
                  <span className="status-dot" />
                  {readyToSubmit ? "Validated and ready" : "Unsaved changes"}
                </span>
              </div>

              <div className="editable-fields">
                {invoiceFields.map((field) => (
                  <div className="field-group" key={field.name}>
                    <label htmlFor={field.name}>
                      {field.label}{field.required && <span className="required-mark"> *</span>}
                    </label>
                    <input
                      id={field.name}
                      name={field.name}
                      type={field.type}
                      step={field.type === "number" ? "0.01" : undefined}
                      min={field.type === "number" ? "0" : undefined}
                      value={editedInvoice[field.name]}
                      onChange={handleInputChange}
                      disabled={submitting}
                      placeholder={field.type === "number" ? "0.00" : undefined}
                      autoComplete="off"
                    />
                  </div>
                ))}
              </div>

              <div className="validation-panel" aria-live="polite">
                <div className="validation-title-row">
                  <h3>Validation</h3>
                  {readyToSubmit && <span className="validation-passed">All checks passed</span>}
                </div>
                {validationErrors.length > 0 ? (
                  <ul className="validation-list">
                    {validationErrors.map((message) => <li key={message}>{message}</li>)}
                  </ul>
                ) : readyToSubmit ? (
                  <p className="validation-copy">The corrected fields pass the required checks.</p>
                ) : (
                  <p className="validation-copy">Save changes to validate required fields, amounts, date, and GSTIN.</p>
                )}
                {extractionValidation && (
                  <p className="extraction-note">
                    Extraction check: {extractionValidation.is_valid ? "passed" : "needs review"}
                    {Array.isArray(extractionValidation.issues) && extractionValidation.issues.length > 0 &&
                      ` — ${extractionValidation.issues.join("; ")}`}
                  </p>
                )}
              </div>

              <div className="action-row">
                <button className="button button-secondary" onClick={handleSaveChanges} disabled={submitting}>
                  {readyToSubmit ? "Validated ✓" : "Save changes"}
                </button>
                <button
                  className="button button-primary"
                  onClick={handleSubmitToFinance}
                  disabled={!readyToSubmit || submitting}
                >
                  {submitting && <span className="spinner" aria-hidden="true" />}
                  {submitting ? "Submitting…" : "Submit to finance"}
                </button>
              </div>
              <p className="local-save-note">Save validates the corrected fields in this page. Drafts are not stored on the server.</p>
              {submissionError && <p className="message message-error" role="alert">{submissionError}</p>}
              {submissionResult && (
                <div className="submission-success" role="status">
                  <div className="success-icon" aria-hidden="true">✓</div>
                  <div>
                    <h3>Finance submission {submissionResult.status}</h3>
                    <p>{submissionResult.message}</p>
                    <dl className="submission-meta">
                      <div><dt>Submission ID</dt><dd>{submissionResult.submission_id}</dd></div>
                      <div><dt>Status</dt><dd>{submissionResult.status}</dd></div>
                    </dl>
                  </div>
                </div>
              )}
            </section>

            <p className="workflow-caption">The finance request uses the corrected values shown above.</p>
          </>
        )}
      </main>
      <footer className="app-footer">Invoice Processing System</footer>
    </div>
  );
}

export default App;
