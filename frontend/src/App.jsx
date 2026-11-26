import { useEffect, useRef, useState } from "react";
import "./App.css";
import {
  API_BASE_URL,
  getApiErrorMessage,
  invoiceApi as axios,
  mapInvoiceFields,
  normalizeApiRecord,
  toFinancePayload,
  toInvoiceRecordPayload,
} from "./invoiceApi";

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

function getRecordStatus(record) {
  if (record.isDirty || !record.id) return "Unsaved changes";
  if (record.submissionStatus === "submitted") return "Submitted";
  return record.validationStatus === "valid" ? "Validated" : "Needs review";
}

function getStatusClass(status) {
  if (status === "Submitted") return "badge-submitted";
  if (status === "Validated") return "badge-validated";
  if (status === "Unsaved changes") return "badge-unsaved";
  return "badge-review";
}

function getSubmissionStatusClass(status) {
  if (status === "submitting") return "badge-submitting";
  return status === "submitted" ? "badge-submitted" : "badge-not-submitted";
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
    search: <><circle cx="10.8" cy="10.8" r="6.8" /><path d="m16 16 4.5 4.5" /></>,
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

function DuplicateStatusBadge({ record }) {
  const isReviewed = record.duplicateReviewDecision === "not_duplicate";
  if (record.duplicateStatus === "confirmed_duplicate") {
    return <span className="duplicate-badge duplicate-badge-confirmed">Confirmed</span>;
  }
  if (record.duplicateStatus === "possible_duplicate") {
    return <span className={`duplicate-badge ${isReviewed ? "duplicate-badge-reviewed" : "duplicate-badge-possible"}`}>{isReviewed ? "Reviewed" : "Possible"}</span>;
  }
  return <span className="duplicate-badge duplicate-badge-clear">No match</span>;
}

function InvoiceTable({ records, onOpen, onEmpty, compact = false }) {
  if (records.length === 0) {
    return (
      <div className="empty-state compact-empty">
        <span className="empty-icon"><Icon name="empty" size={21} /></span>
        <h3>No saved invoices yet</h3>
        <p>Saved invoices from your database will appear here.</p>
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
            <th>Validation</th>
            <th>Duplicate check</th>
            <th>Finance</th>
            <th><span className="visually-hidden">Action</span></th>
          </tr>
        </thead>
        <tbody>
          {records.map((record) => {
            const status = getRecordStatus(record);
            return (
              <tr key={record.localKey}>
                <td>
                  <span className="table-primary">{record.editedInvoice.invoiceNumber || "Invoice pending"}</span>
                  <span className="table-secondary">{record.fileName}</span>
                </td>
                <td>{record.editedInvoice.vendorName || "—"}</td>
                <td>{formatDate(record.editedInvoice.invoiceDate)}</td>
                <td className="align-right amount-cell">{formatCurrency(record.editedInvoice.totalAmount)}</td>
                <td><span className={`status-badge ${getStatusClass(status)}`}><span />{status}</span></td>
                <td><DuplicateStatusBadge record={record} /></td>
                <td><span className={`status-badge ${getSubmissionStatusClass(record.submissionInProgress ? "submitting" : record.submissionStatus)}`}><span />{record.submissionInProgress ? "Submitting" : record.submissionStatus === "submitted" ? "Submitted" : "Not submitted"}</span></td>
                <td className="table-action-cell">
                  <button className="table-action" onClick={() => onOpen(record)} aria-label={`View ${record.editedInvoice.invoiceNumber || record.fileName}`}>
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
  const [recentRecords, setRecentRecords] = useState([]);
  const [dashboardStats, setDashboardStats] = useState(null);
  const [dashboardLoading, setDashboardLoading] = useState(true);
  const [dashboardError, setDashboardError] = useState("");
  const [databaseAvailable, setDatabaseAvailable] = useState(null);
  const [dashboardReloadKey, setDashboardReloadKey] = useState(0);
  const [historyReloadKey, setHistoryReloadKey] = useState(0);
  const [auditReloadKey, setAuditReloadKey] = useState(0);
  const [activeRecordId, setActiveRecordId] = useState(null);
  const [file, setFile] = useState(null);
  const [filePreview, setFilePreview] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [saving, setSaving] = useState(false);
  const [savingRecordId, setSavingRecordId] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [submittingRecordId, setSubmittingRecordId] = useState(null);
  const [reviewingDuplicate, setReviewingDuplicate] = useState(false);
  const [duplicateReviewError, setDuplicateReviewError] = useState("");
  const fileInputRef = useRef(null);
  const selectedPreviewRef = useRef(null);
  const recordPreviewUrls = useRef(new Set());
  const uploadInProgress = useRef(false);
  const saveInProgress = useRef(false);
  const submissionInProgress = useRef(false);

  const activeRecord = records.find((record) => record.localKey === activeRecordId) || null;
  const activeErrors = activeRecord ? validateInvoice(activeRecord.editedInvoice) : [];

  const refreshDashboard = () => {
    setDashboardLoading(true);
    setDashboardError("");
    setDashboardReloadKey((current) => current + 1);
  };

  const refreshHistory = () => setHistoryReloadKey((current) => current + 1);

  useEffect(() => {
    let cancelled = false;

    Promise.all([
      axios.get(`${API_BASE_URL}/api/invoices/stats`),
      axios.get(`${API_BASE_URL}/api/invoices`, { params: { limit: 5, offset: 0 } }),
    ]).then(([statsResponse, invoicesResponse]) => {
      if (cancelled) return;
      setDashboardStats(statsResponse.data);
      setRecentRecords(invoicesResponse.data.items.map((record) => normalizeApiRecord(record)));
      setDatabaseAvailable(true);
    }).catch((error) => {
      if (cancelled) return;
      setDashboardError(getApiErrorMessage(error));
      setDatabaseAvailable(false);
    }).finally(() => {
      if (!cancelled) setDashboardLoading(false);
    });

    return () => { cancelled = true; };
  }, [dashboardReloadKey]);

  useEffect(() => () => {
    if (selectedPreviewRef.current) URL.revokeObjectURL(selectedPreviewRef.current);
    recordPreviewUrls.current.forEach((url) => URL.revokeObjectURL(url));
  }, []);

  const navigate = (nextPage) => {
    setPage(nextPage);
    setMobileNavOpen(false);
  };

  const updateRecord = (localKey, changes) => {
    setRecords((current) => current.map((record) => (
      record.localKey === localKey ? { ...record, ...changes } : record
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
        id: null,
        localKey: `draft-${globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`}`,
        sourceFilename: response.data.filename || file.name,
        fileName: response.data.filename || file.name,
        uploadedAt: new Date().toISOString(),
        previewUrl: recordPreview,
        invoiceResponse: response.data,
        editedInvoice: mapInvoiceFields(structured),
        persistedInvoiceSnapshot: null,
        savedInvoice: null,
        validationStatus: response.data.validation?.is_valid ? "valid" : "needs_review",
        validationIssues: response.data.validation?.issues || [],
        duplicateStatus: response.data.duplicate_check?.classification || "no_duplicate",
        duplicateMatches: response.data.duplicate_check?.matches || [],
        duplicateReviewDecision: null,
        duplicateReviewedCandidateIds: [],
        duplicateReviewReason: "",
        submissionStatus: "not_submitted",
        submissionId: null,
        submissionResult: null,
        submissionError: "",
        saveError: "",
        saveMessage: "",
        isDirty: true,
      };

      setRecords((current) => [record, ...current]);
      setActiveRecordId(record.localKey);
      setDuplicateReviewError("");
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
    if (!activeRecord || activeRecord.submissionStatus === "submitted") return;
    const { name, value } = event.target;
    updateRecord(activeRecord.localKey, {
      editedInvoice: { ...activeRecord.editedInvoice, [name]: value },
      savedInvoice: null,
      isDirty: true,
      saveError: "",
      saveMessage: "",
      submissionError: "",
    });
  };

  const handleSaveChanges = async () => {
    if (!activeRecord || activeRecord.submissionStatus === "submitted" || saveInProgress.current || submitting) return;

    const localKey = activeRecord.localKey;
    const payload = toInvoiceRecordPayload(activeRecord.editedInvoice, activeRecord.sourceFilename);
    saveInProgress.current = true;
    setSaving(true);
    setSavingRecordId(localKey);
    updateRecord(localKey, { saveError: "", saveMessage: "", savedInvoice: null });

    try {
      const response = activeRecord.id
        ? await axios.put(`${API_BASE_URL}/api/invoices/${activeRecord.id}`, payload)
        : await axios.post(`${API_BASE_URL}/api/invoices`, payload, {
          headers: { "Idempotency-Key": activeRecord.localKey },
        });
      const persisted = normalizeApiRecord(response.data, {
        localKey,
        previewUrl: activeRecord.previewUrl,
        invoiceResponse: activeRecord.invoiceResponse,
      });
      const errors = validateInvoice(persisted.editedInvoice);
      const readyToSubmit = errors.length === 0 && persisted.validationStatus === "valid";
      updateRecord(localKey, {
        ...persisted,
        savedInvoice: readyToSubmit ? { ...persisted.editedInvoice } : null,
        saveMessage: readyToSubmit
          ? "Invoice saved to history and validated."
          : "Invoice saved to history, but it still needs review.",
      });
      setDatabaseAvailable(true);
      refreshDashboard();
      refreshHistory();
      setAuditReloadKey((current) => current + 1);
    } catch (error) {
      updateRecord(localKey, { saveError: getApiErrorMessage(error), savedInvoice: null, saveMessage: "" });
    } finally {
      saveInProgress.current = false;
      setSavingRecordId(null);
      setSaving(false);
    }
  };

  const handleSubmitToFinance = async () => {
    if (!activeRecord || activeRecord.submissionStatus === "submitted" || submissionInProgress.current || submitting) return;
    if (!activeRecord.id || activeRecord.isDirty || !activeRecord.savedInvoice) return;

    const errors = validateInvoice(activeRecord.savedInvoice);
    if (errors.length > 0) {
      updateRecord(activeRecord.localKey, { savedInvoice: null });
      return;
    }

    submissionInProgress.current = true;
    setSubmitting(true);
    const localKey = activeRecord.localKey;
    setSubmittingRecordId(localKey);
    updateRecord(localKey, { submissionError: "" });

    try {
      const response = await axios.post(
        `${API_BASE_URL}/api/invoice/submit`,
        toFinancePayload(activeRecord.savedInvoice),
        { headers: { "X-Invoice-ID": activeRecord.id } },
      );
      updateRecord(localKey, {
        submissionResult: response.data,
        submissionStatus: "submitted",
        submissionId: response.data.submission_id,
        validationStatus: "valid",
        validationIssues: [],
        submissionError: "",
      });
      refreshDashboard();
      refreshHistory();
      setAuditReloadKey((current) => current + 1);
    } catch (error) {
      const message = getApiErrorMessage(error);
      updateRecord(localKey, { submissionError: message });
      setAuditReloadKey((current) => current + 1);
      if (error.response?.status === 409 && activeRecord.id) {
        try {
          const refreshed = await axios.get(`${API_BASE_URL}/api/invoices/${activeRecord.id}`);
          updateRecord(localKey, {
            ...normalizeApiRecord(refreshed.data, {
              localKey,
              previewUrl: activeRecord.previewUrl,
              invoiceResponse: activeRecord.invoiceResponse,
            }),
            submissionError: message,
          });
        } catch {
          // The server response remains visible as the submission error.
        }
        refreshHistory();
      }
    } finally {
      submissionInProgress.current = false;
      setSubmittingRecordId(null);
      setSubmitting(false);
    }
  };

  const handleDuplicateReview = async (reason) => {
    if (!activeRecord?.id || reviewingDuplicate) return;
    const localKey = activeRecord.localKey;
    setReviewingDuplicate(true);
    setDuplicateReviewError("");
    try {
      const response = await axios.post(
        `${API_BASE_URL}/api/invoices/${activeRecord.id}/duplicate-review`,
        { decision: "not_duplicate", reason },
      );
      updateRecord(localKey, normalizeApiRecord(response.data, {
        localKey,
        previewUrl: activeRecord.previewUrl,
        invoiceResponse: activeRecord.invoiceResponse,
      }));
      refreshDashboard();
      refreshHistory();
      setAuditReloadKey((current) => current + 1);
    } catch (error) {
      setDuplicateReviewError(getApiErrorMessage(error));
      setAuditReloadKey((current) => current + 1);
      if (error.response?.status === 409) {
        refreshHistory();
        try {
          const refreshed = await axios.get(`${API_BASE_URL}/api/invoices/${activeRecord.id}`);
          updateRecord(localKey, {
            ...normalizeApiRecord(refreshed.data, {
              localKey,
              previewUrl: activeRecord.previewUrl,
              invoiceResponse: activeRecord.invoiceResponse,
            }),
            duplicateReviewError: getApiErrorMessage(error),
          });
        } catch {
          // Keep the review error visible if the invoice cannot be refreshed.
        }
      }
    } finally {
      setReviewingDuplicate(false);
    }
  };

  const openRecord = (record) => {
    setDuplicateReviewError("");
    const existing = records.find((item) => item.id === record.id);
    const selected = existing?.isDirty
      ? existing
      : existing
        ? {
          ...record,
          localKey: existing.localKey,
          previewUrl: existing.previewUrl || record.previewUrl,
          invoiceResponse: existing.invoiceResponse || record.invoiceResponse,
        }
        : record;
    setRecords((current) => current.some((item) => item.localKey === selected.localKey)
      ? current.map((item) => item.localKey === selected.localKey ? selected : item)
      : [selected, ...current]);
    setActiveRecordId(selected.localKey);
    navigate("review");
  };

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
          <div className="topbar-right"><span className={`session-indicator ${databaseAvailable === false ? "storage-offline" : ""}`}><span />{databaseAvailable === null ? "Connecting to storage" : databaseAvailable ? "SQLite storage" : "Storage unavailable"}</span><span className="topbar-avatar">AP</span></div>
        </header>

        <main className="main-content">
          {page === "dashboard" && (
            <DashboardPage
              records={recentRecords}
              stats={dashboardStats}
              loading={dashboardLoading}
              error={dashboardError}
              onNavigate={navigate}
              onOpenRecord={openRecord}
              onRetry={refreshDashboard}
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
              saving={saving && savingRecordId === activeRecord?.localKey}
              isSubmittingRecord={submittingRecordId === activeRecord?.localKey}
              duplicateReviewing={reviewingDuplicate}
              duplicateReviewError={duplicateReviewError}
              auditReloadKey={auditReloadKey}
              onNavigate={navigate}
              onFieldChange={handleFieldChange}
              onSave={handleSaveChanges}
              onSubmit={handleSubmitToFinance}
              onReviewDuplicate={handleDuplicateReview}
              onHistory={() => navigate("history")}
            />
          )}

          {page === "history" && (
            <HistoryPage reloadKey={historyReloadKey} onOpenRecord={openRecord} onNavigate={navigate} />
          )}
        </main>
        <footer className="main-footer"><span>InvoiceFlow</span><span>Saved invoice records are stored in SQLite.</span></footer>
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

function DashboardPage({ records, stats, loading, error, onNavigate, onOpenRecord, onRetry }) {
  const statCards = [
    { label: "Total invoices", value: stats?.total_invoices ?? "—", icon: "file", note: "Stored in database" },
    { label: "Pending review", value: stats?.pending_review ?? "—", icon: "alert", note: "Needs validation" },
    { label: "Validated", value: stats?.validated ?? "—", icon: "check", note: "Passed validation" },
    { label: "Submitted", value: stats?.submitted ?? "—", icon: "arrow", note: "Sent to finance" },
  ];

  return (
    <div className="page-view dashboard-page">
      <PageHeading
        eyebrow="Overview"
        title="Invoice operations"
        description="A current view of invoice processing and finance submission activity."
        action={<button className="button button-primary" onClick={() => onNavigate("upload")}><Icon name="upload" size={17} />Upload invoice</button>}
      />

      <div className="session-notice"><span className="notice-mark"><Icon name="spark" size={15} /></span><span>Dashboard metrics and recent invoices are loaded from the persistent invoice database.</span></div>

      <section className="stats-grid" aria-label="Invoice metrics">
        {statCards.map((stat, index) => (
          <article className="stat-card" key={stat.label}>
            <div className={`stat-icon stat-icon-${index}`}><Icon name={stat.icon} size={18} /></div>
            <div className="stat-label">{stat.label}</div>
            <div className="stat-value">{stat.value}</div>
            <div className="stat-note">{stat.note}</div>
          </article>
        ))}
      </section>

      {error && <div className="inline-alert dashboard-alert" role="alert"><Icon name="alert" size={17} /><span>Invoice statistics could not be loaded: {error}</span><button className="text-button" onClick={onRetry}>Retry</button></div>}

      <section className="panel recent-panel">
        <div className="panel-heading">
          <div><h2>Recent invoices</h2><p>Latest saved invoice records</p></div>
          <button className="quiet-button" onClick={() => onNavigate("history")}>View all invoices <Icon name="arrow" size={15} /></button>
        </div>
        {loading && records.length === 0 ? (
          <div className="loading-state"><span className="spinner spinner-dark" /><span>Loading invoice records…</span></div>
        ) : (
          <InvoiceTable records={records} onOpen={onOpenRecord} onEmpty={() => onNavigate("upload")} compact />
        )}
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

function ReviewPage({
  record, errors, submitting, saving, isSubmittingRecord, duplicateReviewing,
  duplicateReviewError, auditReloadKey, onNavigate, onFieldChange, onSave,
  onSubmit, onReviewDuplicate, onHistory,
}) {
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
  const saved = Boolean(record.savedInvoice && !record.isDirty && record.id);
  const validationIssues = errors.length > 0
    ? errors
    : !record.isDirty ? record.validationIssues : [];
  const hasValidationIssues = validationIssues.length > 0 || (!record.isDirty && record.validationStatus === "needs_review");
  const extractionIssues = record.invoiceResponse?.validation?.issues || [];
  const duplicateBlocked = record.duplicateStatus === "confirmed_duplicate"
    || (record.duplicateStatus === "possible_duplicate" && record.duplicateReviewDecision !== "not_duplicate");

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

      <DuplicateReviewPanel
        record={record}
        reviewing={duplicateReviewing}
        error={duplicateReviewError}
        onReview={onReviewDuplicate}
      />

      <div className="review-grid">
        <section className="panel document-panel">
          <div className="panel-heading document-panel-heading"><div><h2>Source document</h2><p>Uploaded {formatTimestamp(record.uploadedAt)}</p></div><span className="document-type">IMAGE</span></div>
          {record.previewUrl ? (
            <div className="document-image-frame">
              <img src={record.previewUrl} alt={`Uploaded invoice ${record.fileName}`} />
            </div>
          ) : (
            <div className="document-unavailable"><span className="empty-icon"><Icon name="file" size={22} /></span><strong>Image preview unavailable</strong><p>Saved history records contain invoice fields and statuses, without an image preview.</p></div>
          )}
          <div className="document-file-meta"><span className="file-type-icon"><Icon name="file" size={16} /></span><div><strong>{record.fileName}</strong><span>{record.previewUrl ? "Uploaded image" : "Filename saved; no history preview"}</span></div></div>
          {Array.isArray(record.invoiceResponse?.extracted_text) && record.invoiceResponse.extracted_text.length > 0 && (
            <details className="ocr-details">
              <summary>View extracted OCR text <span>{record.invoiceResponse.extracted_text.length} lines</span></summary>
              <div className="ocr-text">{record.invoiceResponse.extracted_text.map((line, index) => <p key={`${index}-${line.text}`}>{line.text}</p>)}</div>
            </details>
          )}
        </section>

        <section className="panel form-panel">
          <div className="form-panel-heading"><div><h2>Invoice details</h2><p>Check every field against the source document.</p></div><div className={`validation-summary ${hasValidationIssues ? "validation-summary-warning" : "validation-summary-success"}`}><span className="validation-summary-icon"><Icon name={hasValidationIssues ? "alert" : "check"} size={15} /></span><span><strong>{hasValidationIssues ? "Needs review" : saved ? "Validated" : "No issues found"}</strong><small>{hasValidationIssues ? `${validationIssues.length || 1} ${validationIssues.length === 1 ? "issue" : "issues"}` : saved ? "Ready for finance" : "Save to confirm"}</small></span></div></div>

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

          <div className={`validation-issues ${hasValidationIssues ? "has-issues" : ""}`} aria-live="polite">
            <div className="validation-issues-heading"><div className="validation-issues-icon"><Icon name={hasValidationIssues ? "alert" : "check"} size={16} /></div><div><strong>{hasValidationIssues ? "Review required fields" : "Validation checks"}</strong><span>{hasValidationIssues ? `${validationIssues.length || 1} issue${validationIssues.length === 1 ? "" : "s"} need attention` : "Required fields, amount totals, date, and GSTIN"}</span></div></div>
            {validationIssues.length > 0 && <ul>{validationIssues.map((message) => <li key={message}>{message}</li>)}</ul>}
            {!hasValidationIssues && extractionIssues.length > 0 && <p className="original-extraction-note">The original OCR result reported {extractionIssues.length} issue{extractionIssues.length === 1 ? "" : "s"}. The corrected values now pass the current checks.</p>}
          </div>

          <div className="form-actions">
            <button className="button button-secondary" onClick={onSave} disabled={submitting || saving || record.submissionStatus === "submitted"}>{saving ? <><span className="spinner spinner-dark" />Saving…</> : saved ? <><Icon name="check" size={16} />Changes saved</> : "Save changes"}</button>
            <button className="button button-primary" onClick={onSubmit} disabled={!saved || errors.length > 0 || duplicateBlocked || record.submissionInProgress || submitting || saving || record.submissionStatus === "submitted"}>
              {isSubmittingRecord ? <><span className="spinner" />Submitting…</> : record.submissionStatus === "submitted" ? <>Submitted <Icon name="check" size={16} /></> : <>Submit to finance <Icon name="arrow" size={16} /></>}
            </button>
          </div>
          {record.submissionInProgress && <div className="submission-in-progress-note" role="status">A finance submission is already in progress for this invoice.</div>}
          <p className="save-disclaimer">Save persists invoice fields and validation results to SQLite. Uploaded image files are not retained in the database.</p>
          {record.saveMessage && <div className="save-confirmation" role="status"><Icon name="check" size={16} /><span>{record.saveMessage}</span></div>}
          {record.saveError && <div className="inline-alert submission-alert" role="alert"><Icon name="alert" size={17} /><span>Could not save invoice: {record.saveError}</span></div>}
          {record.submissionError && <div className="inline-alert submission-alert" role="alert"><Icon name="alert" size={17} /><span>{record.submissionError}</span></div>}
          {record.submissionResult && (
            <div className="submission-result" role="status">
              <div className="submission-result-icon"><Icon name="check" size={17} /></div>
              <div className="submission-result-copy"><strong>Submitted to finance</strong><span>{record.submissionResult.message}</span><div className="submission-result-meta"><span>Submission ID <b>{record.submissionResult.submission_id}</b></span><span>Status <b>{record.submissionResult.status}</b></span></div></div>
            </div>
          )}
        </section>
      </div>

      <InvoiceActivityTimeline invoiceId={record.id} reloadKey={auditReloadKey} />
    </div>
  );
}

function DuplicateReviewPanel({ record, reviewing, error, onReview }) {
  const [reason, setReason] = useState("");
  if (record.duplicateStatus !== "confirmed_duplicate" && record.duplicateStatus !== "possible_duplicate") return null;

  const isConfirmed = record.duplicateStatus === "confirmed_duplicate";
  const matches = record.duplicateMatches || [];
  const reviewed = !isConfirmed
    && record.duplicateReviewDecision === "not_duplicate"
    && (record.duplicateReviewedCandidateIds || []).length === matches.length
    && matches.every((match) => record.duplicateReviewedCandidateIds.includes(match.invoice_id));
  const submitReview = (event) => {
    event.preventDefault();
    if (reason.trim().length >= 5) onReview(reason.trim());
  };

  return (
    <section className={`duplicate-review-panel ${isConfirmed ? "duplicate-review-confirmed" : "duplicate-review-possible"}`} role={isConfirmed ? "alert" : "region"} aria-label="Duplicate invoice review">
      <div className="duplicate-review-heading">
        <span className="duplicate-review-mark"><Icon name={isConfirmed ? "alert" : "history"} size={17} /></span>
        <div>
          <strong>{isConfirmed ? "Confirmed duplicate" : reviewed ? "Possible match reviewed" : "Possible duplicate match"}</strong>
          <p>{isConfirmed
            ? "This invoice matches a saved invoice by invoice number and GSTIN. Finance submission is blocked."
            : reviewed
              ? `Reviewed as a separate invoice. Reason: ${record.duplicateReviewReason}`
              : "Review the matching invoice before submitting. A possible match cannot be submitted until you record a reason."}</p>
        </div>
      </div>
      {matches.length > 0 && (
        <div className="duplicate-match-list">
          {matches.map((match) => (
            <article className="duplicate-match-card" key={match.invoice_id}>
              <div><span>Saved invoice</span><strong>{match.invoice_number || `Invoice ${match.invoice_id}`}</strong></div>
              <div><span>Vendor</span><strong>{match.vendor_name || "—"}</strong></div>
              <div><span>GSTIN</span><strong>{match.vendor_gstin || "Unavailable"}</strong></div>
              <small>Record #{match.invoice_id} · {match.submission_in_progress ? "Submission in progress" : match.submission_status === "submitted" ? "Submitted to finance" : "Not submitted"} · {match.evidence.join(" · ").replaceAll("_", " ")}</small>
            </article>
          ))}
        </div>
      )}
      {!isConfirmed && !reviewed && (
        record.id ? (
          <form className="duplicate-review-form" onSubmit={submitReview}>
            <label htmlFor="duplicate-review-reason">Why is this a different invoice?</label>
            <textarea id="duplicate-review-reason" value={reason} onChange={(event) => setReason(event.target.value)} minLength={5} maxLength={500} required placeholder="Add the reason for marking these records as distinct" />
            <div className="duplicate-review-actions">
              {error && <span role="alert">{error}</span>}
              <button className="button button-secondary" type="submit" disabled={reviewing || reason.trim().length < 5}>
                {reviewing ? "Saving review…" : "Confirm this is a different invoice"}
              </button>
            </div>
          </form>
        ) : (
          <p className="duplicate-review-save-note">Save this invoice to record your review decision.</p>
        )
      )}
    </section>
  );
}

function InvoiceActivityTimeline({ invoiceId, reloadKey }) {
  const [events, setEvents] = useState([]);
  const [loading, setLoading] = useState(Boolean(invoiceId));
  const [error, setError] = useState("");
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    let cancelled = false;
    if (!invoiceId) {
      return () => { cancelled = true; };
    }

    const timer = window.setTimeout(() => {
      setLoading(true);
      setError("");
      axios.get(`${API_BASE_URL}/api/invoices/${invoiceId}/audit`)
        .then((response) => { if (!cancelled) setEvents(response.data); })
        .catch((requestError) => { if (!cancelled) setError(getApiErrorMessage(requestError)); })
        .finally(() => { if (!cancelled) setLoading(false); });
    }, 0);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [invoiceId, reloadKey, retryCount]);

  if (!invoiceId) {
    return (
      <section className="panel activity-panel" aria-labelledby="activity-title">
        <div className="panel-heading"><div><h2 id="activity-title">Invoice activity</h2><p>Recorded changes and processing events</p></div></div>
        <div className="activity-feedback">Save this invoice to begin its activity timeline.</div>
      </section>
    );
  }

  return (
    <section className="panel activity-panel" aria-labelledby="activity-title">
      <div className="panel-heading"><div><h2 id="activity-title">Invoice activity</h2><p>Recorded changes and processing events</p></div></div>
      {error ? (
        <div className="activity-feedback activity-error" role="alert"><span>{error}</span><button className="text-button" onClick={() => setRetryCount((count) => count + 1)}>Try again</button></div>
      ) : loading ? (
        <div className="loading-state"><span className="spinner spinner-dark" /><span>Loading invoice activity…</span></div>
      ) : events.length === 0 ? (
        <div className="activity-feedback">No activity recorded yet.</div>
      ) : (
        <ol className="activity-timeline">
          {events.map((event) => (
            <li className="activity-event" key={event.id}>
              <span className="activity-event-marker" />
              <div className="activity-event-content">
                <div className="activity-event-header"><strong>{event.description}</strong><time dateTime={event.timestamp}>{formatTimestamp(event.timestamp)}</time></div>
                {event.details?.changed_fields && (
                  <ul className="activity-changes">
                    {Object.entries(event.details.changed_fields).map(([field, change]) => (
                      <li key={field}><span>{field.replaceAll("_", " ")}</span><code>{String(change.old ?? "—")} → {String(change.new ?? "—")}</code></li>
                    ))}
                  </ul>
                )}
                {event.details?.reason && <p className="activity-event-note">Reason: {event.details.reason}</p>}
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function HistoryPage({ reloadKey, onOpenRecord, onNavigate }) {
  const limit = 10;
  const [search, setSearch] = useState("");
  const [validationFilter, setValidationFilter] = useState("");
  const [submissionFilter, setSubmissionFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState({ items: [], total: 0 });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setLoading(true);
      setError("");
      const params = { limit, offset };
      if (search.trim()) params.q = search.trim();
      if (validationFilter) params.validation_status = validationFilter;
      if (submissionFilter) params.submission_status = submissionFilter;

      try {
        const response = await axios.get(`${API_BASE_URL}/api/invoices`, { params });
        if (!cancelled) {
          setResult({ ...response.data, items: response.data.items.map((invoice) => normalizeApiRecord(invoice)) });
        }
      } catch (requestError) {
        if (!cancelled) setError(getApiErrorMessage(requestError));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }, search ? 250 : 0);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [search, validationFilter, submissionFilter, offset, reloadKey, retryCount]);

  const hasFilters = Boolean(search || validationFilter || submissionFilter);
  const pageNumber = Math.floor(offset / limit) + 1;
  const pageCount = Math.max(1, Math.ceil(result.total / limit));

  return (
    <div className="page-view history-page">
      <PageHeading eyebrow="Workspace records" title="Invoice history" description="Search, filter, and review invoices saved in the database." action={<button className="button button-primary" onClick={() => onNavigate("upload")}><Icon name="upload" size={16} />Upload invoice</button>} />
      <section className="panel history-panel">
        <div className="panel-heading history-panel-heading"><div><h2>Saved invoices</h2><p>{loading ? "Loading database records…" : `${result.total} invoice${result.total === 1 ? "" : "s"} found`}</p></div><span className="database-tag">SQLITE DATABASE</span></div>
        <div className="history-controls">
          <label className="history-search"><Icon name="search" size={17} /><input value={search} onChange={(event) => { setSearch(event.target.value); setOffset(0); }} placeholder="Search invoice number or vendor" aria-label="Search invoice number or vendor" /></label>
          <label className="filter-select-label"><span>Validation</span><select value={validationFilter} onChange={(event) => { setValidationFilter(event.target.value); setOffset(0); }}><option value="">All statuses</option><option value="valid">Validated</option><option value="needs_review">Needs review</option></select></label>
          <label className="filter-select-label"><span>Finance</span><select value={submissionFilter} onChange={(event) => { setSubmissionFilter(event.target.value); setOffset(0); }}><option value="">All statuses</option><option value="not_submitted">Not submitted</option><option value="submitted">Submitted</option></select></label>
        </div>
        {error ? (
          <div className="history-feedback history-error" role="alert"><span className="empty-icon"><Icon name="alert" size={21} /></span><h3>Invoice history is unavailable</h3><p>{error}</p><button className="button button-secondary" onClick={() => setRetryCount((current) => current + 1)}>Try again</button></div>
        ) : loading ? (
          <div className="loading-state"><span className="spinner spinner-dark" /><span>Loading invoice history…</span></div>
        ) : result.items.length > 0 ? (
          <>
            <InvoiceTable records={result.items} onOpen={onOpenRecord} />
            <div className="pagination-bar"><span>Showing {offset + 1}–{Math.min(offset + result.items.length, result.total)} of {result.total}</span><div><button className="button button-secondary" onClick={() => setOffset(Math.max(0, offset - limit))} disabled={offset === 0}>Previous</button><span className="page-count">Page {pageNumber} of {pageCount}</span><button className="button button-secondary" onClick={() => setOffset(offset + limit)} disabled={offset + limit >= result.total}>Next</button></div></div>
          </>
        ) : hasFilters ? (
          <div className="history-feedback"><span className="empty-icon"><Icon name="search" size={21} /></span><h3>No matching invoices</h3><p>Try another invoice number, vendor, or status filter.</p><button className="text-button" onClick={() => { setSearch(""); setValidationFilter(""); setSubmissionFilter(""); setOffset(0); }}>Clear filters</button></div>
        ) : (
          <div className="empty-state history-empty">
            <span className="empty-icon"><Icon name="history" size={23} /></span>
            <h3>No saved invoices yet</h3>
            <p>Once you process and save an invoice, its details and status will be stored here.</p>
            <button className="button button-secondary" onClick={() => onNavigate("upload")}><Icon name="upload" size={16} />Upload an invoice</button>
          </div>
        )}
      </section>
    </div>
  );
}

export default App;
