import { useEffect, useRef, useState } from "react";
import axios from "axios";
import "./App.css";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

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

const navigation = [
  { id: "dashboard", label: "Dashboard", icon: "dashboard" },
  { id: "upload", label: "Upload invoice", icon: "upload" },
  { id: "review", label: "Invoice review", icon: "review" },
  { id: "history", label: "Invoice history", icon: "history" },
];

const pageTitles = {
  dashboard: "Dashboard",
  upload: "Upload invoice",
  review: "Invoice review",
  history: "Invoice history",
};

const numericFields = ["subtotal", "cgst", "sgst", "totalAmount"];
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
  for (const field of [...numericFields, "igst"]) {
    const rawValue = String(values[field] ?? "").trim();
    if (!rawValue && field === "igst") {
      amounts.igst = 0;
      continue;
    }
    if (!rawValue) continue;

    const amount = Number(rawValue);
    const label = invoiceFields.find((item) => item.name === field).label;
    if (!Number.isFinite(amount)) {
      errors.push(`${label} must be a number.`);
    } else if (amount < 0) {
      errors.push(`${label} cannot be negative.`);
    } else {
      amounts[field] = amount;
    }
  }

  const allAmountsValid = [...numericFields, "igst"].every(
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

function mapInvoiceFields(structured) {
  return {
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
  };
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

function getApiErrorMessage(error) {
  const detail = error.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((issue) => issue.msg).filter(Boolean).join(" ");
  if (detail?.issues) return `${detail.message || "Request failed"}: ${detail.issues.join("; ")}`;
  if (detail?.message) return detail.message;
  return error.message || "The request failed. Please try again.";
}

function getRecordStatus(record) {
  if (record.submissionResult) return "Submitted";
  if (record.savedInvoice) return "Validated";
  return validateInvoice(record.editedInvoice).length === 0 ? "Ready to validate" : "Needs review";
}

function getStatusClass(status) {
  if (status === "Submitted") return "badge-submitted";
  if (status === "Validated") return "badge-validated";
  if (status === "Ready to validate") return "badge-ready";
  return "badge-review";
}

function formatCurrency(value) {
  if (value === null || value === undefined || value === "" || !Number.isFinite(Number(value))) {
    return "—";
  }
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(Number(value));
}

function formatDate(value) {
  if (!value) return "—";
  const parsed = new Date(`${value}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return value;
  return new Intl.DateTimeFormat("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  }).format(parsed);
}

function formatTimestamp(value) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

function formatFileSize(size) {
  if (size < 1024 * 1024) return `${Math.max(1, Math.round(size / 1024))} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function fieldErrorFor(fieldName, errors) {
  const matchers = {
    invoiceNumber: ["Invoice number"],
    invoiceDate: ["Invoice date"],
    vendorName: ["Vendor name"],
    vendorGstin: ["Vendor GSTIN"],
    customerName: ["Customer name"],
    subtotal: ["Subtotal"],
    cgst: ["CGST"],
    sgst: ["SGST"],
    igst: ["IGST"],
    totalAmount: ["Total amount", "Invoice total"],
  };
  return errors.find((error) => matchers[fieldName].some((label) => error.startsWith(label))) || "";
}

function Icon({ name, size = 18 }) {
  const iconPaths = {
    dashboard: <><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></>,
    upload: <><path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5" /><path d="M4 15.5v3A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5v-3" /></>,
    review: <><path d="M7 3.75h7l4 4V20a1 1 0 0 1-1 1H7a2 2 0 0 1-2-2V5.75a2 2 0 0 1 2-2Z" /><path d="M14 4v4h4M8.5 13h7M8.5 16.5h5" /></>,
    history: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3.5 2" /></>,
    file: <><path d="M7 3.75h7l4 4V20a1 1 0 0 1-1 1H7a2 2 0 0 1-2-2V5.75a2 2 0 0 1 2-2Z" /><path d="M14 4v4h4" /></>,
    check: <path d="m5 12.5 4.2 4.2L19.5 6.5" />,
    alert: <><path d="M12 3.5 21 20H3L12 3.5Z" /><path d="M12 9v4.5m0 3h.01" /></>,
    arrow: <><path d="M5 12h14m-6-6 6 6-6 6" /></>,
    menu: <><path d="M4 7h16M4 12h16M4 17h16" /></>,
    close: <><path d="m6 6 12 12M18 6 6 18" /></>,
    spark: <><path d="m12 3 1.6 5.4L19 10l-5.4 1.6L12 17l-1.6-5.4L5 10l5.4-1.6L12 3Z" /><path d="m19 15 .8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8L19 15Z" /></>,
    empty: <><rect x="4" y="3" width="16" height="18" rx="2" /><path d="M8 8h8M8 12h8M8 16h4" /></>,
  };

  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {iconPaths[name] || iconPaths.file}
    </svg>
  );
}

function InvoiceTable({ records, onOpen, onEmpty, compact = false }) {
  if (records.length === 0) {
    return (
      <div className="empty-state compact-empty">
        <span className="empty-icon"><Icon name="empty" size={21} /></span>
        <h3>No invoices in this session</h3>
        <p>Processed invoices will appear here while this page remains open.</p>
        {onEmpty && <button className="text-button" onClick={onEmpty}>Upload an invoice <Icon name="arrow" size={15} /></button>}
      </div>
    );
  }

  return (
    <div className="table-scroll">
      <table className={`invoice-table ${compact ? "invoice-table-compact" : ""}`}>
        <thead>
          <tr>
            <th>Invoice</th>
            <th>Vendor</th>
            <th>Invoice date</th>
            <th className="align-right">Amount</th>
            <th>Status</th>
            <th><span className="visually-hidden">Action</span></th>
          </tr>
        </thead>
        <tbody>
          {records.map((record) => {
            const status = getRecordStatus(record);
            return (
              <tr key={record.id}>
                <td>
                  <span className="table-primary">{record.editedInvoice.invoiceNumber || "Invoice pending"}</span>
                  <span className="table-secondary">{record.fileName}</span>
                </td>
                <td>{record.editedInvoice.vendorName || "—"}</td>
                <td>{formatDate(record.editedInvoice.invoiceDate)}</td>
                <td className="align-right amount-cell">{formatCurrency(record.editedInvoice.totalAmount)}</td>
                <td><span className={`status-badge ${getStatusClass(status)}`}><span />{status}</span></td>
                <td className="table-action-cell">
                  <button className="table-action" onClick={() => onOpen(record.id)} aria-label={`Review ${record.editedInvoice.invoiceNumber || record.fileName}`}>
                    <Icon name="arrow" size={16} />
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function App() {
  const [page, setPage] = useState("dashboard");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [records, setRecords] = useState([]);
  const [activeRecordId, setActiveRecordId] = useState(null);
  const [file, setFile] = useState(null);
  const [filePreview, setFilePreview] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submittingRecordId, setSubmittingRecordId] = useState(null);
  const fileInputRef = useRef(null);
  const selectedPreviewRef = useRef(null);
  const recordPreviewUrls = useRef(new Set());
  const uploadInProgress = useRef(false);
  const submissionInProgress = useRef(false);

  const activeRecord = records.find((record) => record.id === activeRecordId) || null;
  const activeErrors = activeRecord ? validateInvoice(activeRecord.editedInvoice) : [];

  useEffect(() => () => {
    if (selectedPreviewRef.current) URL.revokeObjectURL(selectedPreviewRef.current);
    recordPreviewUrls.current.forEach((url) => URL.revokeObjectURL(url));
  }, []);

  const navigate = (nextPage) => {
    setPage(nextPage);
    setMobileNavOpen(false);
  };

  const updateRecord = (recordId, changes) => {
    setRecords((current) => current.map((record) => (
      record.id === recordId ? { ...record, ...changes } : record
    )));
  };

  const selectFile = (selectedFile) => {
    if (!selectedFile || uploadInProgress.current) return;
    const supported = /\.(png|jpe?g)$/i.test(selectedFile.name);
    if (!supported) {
      if (selectedPreviewRef.current) URL.revokeObjectURL(selectedPreviewRef.current);
      selectedPreviewRef.current = null;
      setFilePreview("");
      setFile(null);
      setUploadError("This file type is not supported. Choose a PNG or JPG image.");
      return;
    }

    if (selectedPreviewRef.current) URL.revokeObjectURL(selectedPreviewRef.current);
    const preview = URL.createObjectURL(selectedFile);
    selectedPreviewRef.current = preview;
    setFilePreview(preview);
    setFile(selectedFile);
    setUploadError("");
  };

  const handleFileInput = (event) => {
    selectFile(event.target.files?.[0]);
    event.target.value = "";
  };

  const handleDrop = (event) => {
    event.preventDefault();
    setIsDragging(false);
    selectFile(event.dataTransfer.files?.[0]);
  };

  const handleUpload = async () => {
    if (uploadInProgress.current || uploading) return;
    if (!file) {
      setUploadError("Choose an invoice image before processing.");
      return;
    }

    uploadInProgress.current = true;
    setUploading(true);
    setUploadError("");
    const formData = new FormData();
    formData.append("file", file);

    try {
      const response = await axios.post(`${API_BASE_URL}/api/invoice/upload`, formData);
      const structured = response.data?.structured_invoice;
      if (!structured) throw new Error("The server did not return structured invoice data.");

      const recordPreview = URL.createObjectURL(file);
      recordPreviewUrls.current.add(recordPreview);
      const record = {
        id: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`,
        fileName: response.data.filename || file.name,
        uploadedAt: new Date().toISOString(),
        previewUrl: recordPreview,
        invoiceResponse: response.data,
        editedInvoice: mapInvoiceFields(structured),
        savedInvoice: null,
        submissionResult: null,
        submissionError: "",
      };

      setRecords((current) => [record, ...current]);
      setActiveRecordId(record.id);
      if (selectedPreviewRef.current) URL.revokeObjectURL(selectedPreviewRef.current);
      selectedPreviewRef.current = null;
      setFile(null);
      setFilePreview("");
      setPage("review");
    } catch (error) {
      setUploadError(getApiErrorMessage(error));
    } finally {
      uploadInProgress.current = false;
      setUploading(false);
    }
  };

  const handleFieldChange = (event) => {
    if (!activeRecord || activeRecord.submissionResult) return;
    const { name, value } = event.target;
    updateRecord(activeRecord.id, {
      editedInvoice: { ...activeRecord.editedInvoice, [name]: value },
      savedInvoice: null,
      submissionResult: null,
      submissionError: "",
    });
  };

  const handleSaveChanges = () => {
    if (!activeRecord || activeRecord.submissionResult || submitting) return;
    const errors = validateInvoice(activeRecord.editedInvoice);
    updateRecord(activeRecord.id, {
      savedInvoice: errors.length === 0 ? { ...activeRecord.editedInvoice } : null,
    });
  };

  const handleSubmitToFinance = async () => {
    if (!activeRecord || activeRecord.submissionResult || submissionInProgress.current || submitting) return;
    if (!activeRecord.savedInvoice) return;

    const errors = validateInvoice(activeRecord.savedInvoice);
    if (errors.length > 0) {
      updateRecord(activeRecord.id, { savedInvoice: null });
      return;
    }

    submissionInProgress.current = true;
    setSubmitting(true);
    setSubmittingRecordId(activeRecord.id);
    updateRecord(activeRecord.id, { submissionError: "", submissionResult: null });

    try {
      const response = await axios.post(
        `${API_BASE_URL}/api/invoice/submit`,
        toFinancePayload(activeRecord.savedInvoice),
      );
      updateRecord(activeRecord.id, { submissionResult: response.data, submissionError: "" });
    } catch (error) {
      updateRecord(activeRecord.id, { submissionError: getApiErrorMessage(error) });
    } finally {
      submissionInProgress.current = false;
      setSubmittingRecordId(null);
      setSubmitting(false);
    }
  };

  const openRecord = (recordId) => {
    setActiveRecordId(recordId);
    navigate("review");
  };

  const processedCount = records.length;
  const submittedCount = records.filter((record) => record.submissionResult).length;
  const validatedCount = records.filter((record) => record.savedInvoice && !record.submissionResult).length;
  const reviewCount = processedCount - submittedCount - validatedCount;

  const dashboardStats = [
    { label: "Processed this session", value: processedCount, icon: "file", note: "Invoices processed" },
    { label: "Pending review", value: reviewCount, icon: "alert", note: "Awaiting validation" },
    { label: "Validated", value: validatedCount, icon: "check", note: "Saved in this session" },
    { label: "Submitted", value: submittedCount, icon: "arrow", note: "Sent to finance" },
  ];

  const pageTitle = pageTitles[page] || pageTitles.dashboard;

  return (
    <div className="app-shell">
      {mobileNavOpen && <button className="sidebar-scrim" onClick={() => setMobileNavOpen(false)} aria-label="Close navigation" />}
      <aside className={`sidebar ${mobileNavOpen ? "sidebar-open" : ""}`}>
        <div className="brand-lockup">
          <span className="brand-mark" aria-hidden="true"><Icon name="review" size={21} /></span>
          <span className="brand-name">Invoice<span>Flow</span></span>
          <button className="sidebar-close" onClick={() => setMobileNavOpen(false)} aria-label="Close menu"><Icon name="close" /></button>
        </div>

        <div className="nav-section-label">Workspace</div>
        <nav className="primary-nav" aria-label="Primary navigation">
          {navigation.map((item) => (
            <button
              key={item.id}
              className={`nav-link ${page === item.id ? "nav-link-active" : ""}`}
              onClick={() => navigate(item.id)}
              aria-current={page === item.id ? "page" : undefined}
            >
              <Icon name={item.icon} size={18} />
              <span>{item.label}</span>
              {item.id === "review" && records.length > 0 && <span className="nav-count">{records.length}</span>}
            </button>
          ))}
        </nav>

        <div className="sidebar-bottom">
          <div className="engine-card">
            <span className="engine-icon"><Icon name="spark" size={16} /></span>
            <div><strong>Processing engine</strong><span>OCR + rule validation</span></div>
            <span className="engine-status" title="Engine configured" />
          </div>
          <div className="workspace-user">
            <span className="user-avatar">AP</span>
            <span className="user-copy"><strong>Finance workspace</strong><small>Local session</small></span>
            <span className="workspace-menu-dot" aria-hidden="true">···</span>
          </div>
        </div>
      </aside>

      <div className="main-shell">
        <header className="topbar">
          <button className="mobile-menu-button" onClick={() => setMobileNavOpen(true)} aria-label="Open navigation"><Icon name="menu" /></button>
          <div className="breadcrumbs"><span>Workspace</span><span className="breadcrumb-separator">/</span><strong>{pageTitle}</strong></div>
          <div className="topbar-right"><span className="session-indicator"><span />Session data only</span><span className="topbar-avatar">AP</span></div>
        </header>

        <main className="main-content">
          {page === "dashboard" && (
            <DashboardPage
              records={records}
              stats={dashboardStats}
              onNavigate={navigate}
              onOpenRecord={openRecord}
            />
          )}

          {page === "upload" && (
            <UploadPage
              file={file}
              previewUrl={filePreview}
              isDragging={isDragging}
              uploading={uploading}
              error={uploadError}
              fileInputRef={fileInputRef}
              onFileInput={handleFileInput}
              onBrowse={() => fileInputRef.current?.click()}
              onDragEnter={(event) => { event.preventDefault(); setIsDragging(true); }}
              onDragOver={(event) => event.preventDefault()}
              onDragLeave={(event) => { event.preventDefault(); setIsDragging(false); }}
              onDrop={handleDrop}
              onUpload={handleUpload}
            />
          )}

          {page === "review" && (
            <ReviewPage
              record={activeRecord}
              errors={activeErrors}
              submitting={submitting}
              isSubmittingRecord={submittingRecordId === activeRecord?.id}
              onNavigate={navigate}
              onFieldChange={handleFieldChange}
              onSave={handleSaveChanges}
              onSubmit={handleSubmitToFinance}
              onHistory={() => navigate("history")}
            />
          )}

          {page === "history" && (
            <HistoryPage records={records} onOpenRecord={openRecord} onNavigate={navigate} />
          )}
        </main>
        <footer className="main-footer"><span>InvoiceFlow</span><span>Invoice data remains in this browser session.</span></footer>
      </div>
    </div>
  );
}

function PageHeading({ eyebrow, title, description, action }) {
  return (
    <div className="page-heading">
      <div>
        {eyebrow && <div className="page-eyebrow">{eyebrow}</div>}
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {action && <div className="page-heading-action">{action}</div>}
    </div>
  );
}

function DashboardPage({ records, stats, onNavigate, onOpenRecord }) {
  return (
    <div className="page-view dashboard-page">
      <PageHeading
        eyebrow="Overview"
        title="Invoice operations"
        description="A clear view of the invoices processed in this session."
        action={<button className="button button-primary" onClick={() => onNavigate("upload")}><Icon name="upload" size={17} />Upload invoice</button>}
      />

      <div className="session-notice"><span className="notice-mark"><Icon name="spark" size={15} /></span><span>These metrics reflect this open session. Persistent dashboard statistics are not available from the backend.</span></div>

      <section className="stats-grid" aria-label="Invoice metrics">
        {stats.map((stat, index) => (
          <article className="stat-card" key={stat.label}>
            <div className={`stat-icon stat-icon-${index}`}><Icon name={stat.icon} size={18} /></div>
            <div className="stat-label">{stat.label}</div>
            <div className="stat-value">{stat.value}</div>
            <div className="stat-note">{stat.note}</div>
          </article>
        ))}
      </section>

      <section className="panel recent-panel">
        <div className="panel-heading">
          <div><h2>Recent invoices</h2><p>Invoices processed in the current browser session</p></div>
          <button className="quiet-button" onClick={() => onNavigate("history")}>View session history <Icon name="arrow" size={15} /></button>
        </div>
        <InvoiceTable records={records.slice(0, 5)} onOpen={onOpenRecord} onEmpty={() => onNavigate("upload")} compact />
      </section>

    </div>
  );
}

function UploadPage({
  file, previewUrl, isDragging, uploading, error, fileInputRef,
  onFileInput, onBrowse, onDragEnter, onDragOver, onDragLeave, onDrop, onUpload,
}) {
  return (
    <div className="page-view upload-page">
      <PageHeading eyebrow="Document intake" title="Upload an invoice" description="Add a document to extract and review its financial details." />

      <section className="panel upload-workspace">
        <div className="upload-intro"><span className="upload-intro-icon"><Icon name="upload" size={20} /></span><div><h2>Invoice document</h2><p>Upload an image to start the processing workflow.</p></div></div>
        <div
          className={`drop-zone ${isDragging ? "drop-zone-active" : ""} ${file ? "drop-zone-selected" : ""}`}
          onDragEnter={onDragEnter}
          onDragOver={onDragOver}
          onDragLeave={onDragLeave}
          onDrop={onDrop}
        >
          {file && previewUrl ? (
            <div className="selected-file-preview"><img src={previewUrl} alt={`Preview of ${file.name}`} /><div className="preview-scrim" /></div>
          ) : <span className="drop-icon"><Icon name="upload" size={23} /></span>}
          <div className="drop-content">
            <h3>{file ? "Document ready to process" : "Drag and drop your invoice here"}</h3>
            <p>{file ? "Confirm the selected image, then continue to extraction." : "or browse from your computer"}</p>
            <button type="button" className="button button-secondary browse-button" onClick={onBrowse} disabled={uploading}>Browse files</button>
            <input ref={fileInputRef} className="visually-hidden" type="file" accept=".png,.jpg,.jpeg,image/png,image/jpeg" onChange={onFileInput} aria-label="Choose invoice image" />
            <span className="supported-formats">Supported formats: PNG, JPG, JPEG</span>
          </div>
        </div>

        {file && (
          <div className="selected-file-row">
            <span className="file-type-icon"><Icon name="file" size={18} /></span>
            <div className="selected-file-copy"><strong>{file.name}</strong><span>{formatFileSize(file.size)} · Ready for processing</span></div>
            <span className="file-ready-mark"><Icon name="check" size={16} /></span>
          </div>
        )}

        {error && <div className="inline-alert" role="alert"><Icon name="alert" size={17} /><span>{error}</span></div>}

        <div className="upload-footer">
          <p><strong>What happens next?</strong> OCR reads the document, then extracted fields are available for review.</p>
          <button className="button button-primary" onClick={onUpload} disabled={!file || uploading}>
            {uploading ? <><span className="spinner" />Processing invoice…</> : <>Upload and process <Icon name="arrow" size={16} /></>}
          </button>
        </div>
      </section>

      {uploading && <div className="processing-banner" role="status"><span className="processing-pulse" /><div><strong>Processing your invoice</strong><span>OCR and field extraction may take a moment.</span></div></div>}
    </div>
  );
}

function ReviewPage({ record, errors, submitting, isSubmittingRecord, onNavigate, onFieldChange, onSave, onSubmit, onHistory }) {
  if (!record) {
    return (
      <div className="page-view review-page">
        <PageHeading eyebrow="Document workspace" title="Invoice review" description="Review extracted information and prepare an invoice for finance." />
        <section className="panel empty-state page-empty-state">
          <span className="empty-icon"><Icon name="empty" size={23} /></span>
          <h2>No invoice selected</h2>
          <p>Upload an invoice image to begin reviewing its extracted details.</p>
          <button className="button button-primary" onClick={() => onNavigate("upload")}><Icon name="upload" size={16} />Upload invoice</button>
          <button className="text-button" onClick={onHistory}>View session history <Icon name="arrow" size={15} /></button>
        </section>
      </div>
    );
  }

  const status = getRecordStatus(record);
  const saved = Boolean(record.savedInvoice);
  const extractionIssues = record.invoiceResponse?.validation?.issues || [];

  return (
    <div className="page-view review-page">
      <PageHeading
        eyebrow="Document workspace"
        title="Invoice review"
        description="Verify the extracted values, resolve any issues, then submit the corrected invoice."
        action={<button className="button button-secondary" onClick={() => onNavigate("upload")}><Icon name="upload" size={16} />New invoice</button>}
      />

      <div className="review-toolbar">
        <div className="review-document-title"><span className="document-title-icon"><Icon name="file" size={17} /></span><span><strong>{record.editedInvoice.invoiceNumber || "Invoice details"}</strong><small>{record.fileName}</small></span></div>
        <span className={`status-badge ${getStatusClass(status)} review-status`}><span />{status}</span>
      </div>

      <div className="review-grid">
        <section className="panel document-panel">
          <div className="panel-heading document-panel-heading"><div><h2>Source document</h2><p>Uploaded {formatTimestamp(record.uploadedAt)}</p></div><span className="document-type">IMAGE</span></div>
          <div className="document-image-frame">
            <img src={record.previewUrl} alt={`Uploaded invoice ${record.fileName}`} />
          </div>
          <div className="document-file-meta"><span className="file-type-icon"><Icon name="file" size={16} /></span><div><strong>{record.fileName}</strong><span>Original uploaded image</span></div></div>
          {Array.isArray(record.invoiceResponse?.extracted_text) && record.invoiceResponse.extracted_text.length > 0 && (
            <details className="ocr-details">
              <summary>View extracted OCR text <span>{record.invoiceResponse.extracted_text.length} lines</span></summary>
              <div className="ocr-text">{record.invoiceResponse.extracted_text.map((line, index) => <p key={`${index}-${line.text}`}>{line.text}</p>)}</div>
            </details>
          )}
        </section>

        <section className="panel form-panel">
          <div className="form-panel-heading"><div><h2>Invoice details</h2><p>Check every field against the source document.</p></div><div className={`validation-summary ${errors.length ? "validation-summary-warning" : "validation-summary-success"}`}><span className="validation-summary-icon"><Icon name={errors.length ? "alert" : "check"} size={15} /></span><span><strong>{errors.length ? "Needs review" : saved ? "Validated" : "No issues found"}</strong><small>{errors.length ? `${errors.length} ${errors.length === 1 ? "issue" : "issues"}` : saved ? "Ready for finance" : "Save to confirm"}</small></span></div></div>

          <div className="form-fields">
            {invoiceFields.map((field) => {
              const fieldError = fieldErrorFor(field.name, errors);
              return (
                <div className={`field-group ${fieldError ? "field-group-error" : ""}`} key={field.name}>
                  <label htmlFor={field.name}>{field.label}{field.required && <span className="required-star"> *</span>}</label>
                  <input
                    id={field.name}
                    name={field.name}
                    type={field.type}
                    step={field.type === "number" ? "0.01" : undefined}
                    min={field.type === "number" ? "0" : undefined}
                    value={record.editedInvoice[field.name]}
                    onChange={onFieldChange}
                    placeholder={field.type === "number" ? "0.00" : field.type === "date" ? undefined : "Enter value"}
                    aria-invalid={Boolean(fieldError)}
                    aria-describedby={fieldError ? `${field.name}-error` : undefined}
                    autoComplete="off"
                    disabled={submitting || Boolean(record.submissionResult)}
                  />
                  {fieldError && <span className="field-error" id={`${field.name}-error`}>{fieldError}</span>}
                </div>
              );
            })}
          </div>

          <div className={`validation-issues ${errors.length ? "has-issues" : ""}`} aria-live="polite">
            <div className="validation-issues-heading"><div className="validation-issues-icon"><Icon name={errors.length ? "alert" : "check"} size={16} /></div><div><strong>{errors.length ? "Review required fields" : "Validation checks"}</strong><span>{errors.length ? `${errors.length} issue${errors.length === 1 ? "" : "s"} need attention` : "Required fields, amount totals, date, and GSTIN"}</span></div></div>
            {errors.length > 0 && <ul>{errors.map((message) => <li key={message}>{message}</li>)}</ul>}
            {errors.length === 0 && extractionIssues.length > 0 && <p className="original-extraction-note">The original OCR result reported {extractionIssues.length} issue{extractionIssues.length === 1 ? "" : "s"}. The corrected values now pass the current checks.</p>}
          </div>

          <div className="form-actions">
            <button className="button button-secondary" onClick={onSave} disabled={submitting || Boolean(record.submissionResult)}>{saved ? <><Icon name="check" size={16} />Changes validated</> : "Save changes"}</button>
            <button className="button button-primary" onClick={onSubmit} disabled={!saved || errors.length > 0 || submitting || Boolean(record.submissionResult)}>
              {isSubmittingRecord ? <><span className="spinner" />Submitting…</> : <>Submit to finance <Icon name="arrow" size={16} /></>}
            </button>
          </div>
          <p className="save-disclaimer">Save validates this invoice in the current session. Drafts are not stored on the server.</p>
          {record.submissionError && <div className="inline-alert submission-alert" role="alert"><Icon name="alert" size={17} /><span>{record.submissionError}</span></div>}
          {record.submissionResult && (
            <div className="submission-result" role="status">
              <div className="submission-result-icon"><Icon name="check" size={17} /></div>
              <div className="submission-result-copy"><strong>Submitted to finance</strong><span>{record.submissionResult.message}</span><div className="submission-result-meta"><span>Submission ID <b>{record.submissionResult.submission_id}</b></span><span>Status <b>{record.submissionResult.status}</b></span></div></div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function HistoryPage({ records, onOpenRecord, onNavigate }) {
  return (
    <div className="page-view history-page">
      <PageHeading eyebrow="Workspace records" title="Invoice history" description="Review invoices processed during this open session." action={records.length > 0 && <button className="button button-primary" onClick={() => onNavigate("upload")}><Icon name="upload" size={16} />Upload invoice</button>} />
      <section className="panel history-panel">
        <div className="panel-heading history-panel-heading"><div><h2>Processed invoices</h2><p>{records.length ? `${records.length} invoice${records.length === 1 ? "" : "s"} in this session` : "No invoices have been processed in this session"}</p></div><span className="session-only-tag">SESSION ONLY</span></div>
        {records.length > 0 ? (
          <InvoiceTable records={records} onOpen={onOpenRecord} onEmpty={() => onNavigate("upload")} />
        ) : (
          <div className="empty-state history-empty">
            <span className="empty-icon"><Icon name="history" size={23} /></span>
            <h3>Your session history is empty</h3>
            <p>Processed invoices appear here while this app session is open. Permanent invoice history is not available from the backend yet.</p>
            <button className="button button-secondary" onClick={() => onNavigate("upload")}><Icon name="upload" size={16} />Upload an invoice</button>
          </div>
        )}
      </section>
    </div>
  );
}

export default App;
