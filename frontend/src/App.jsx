import { useEffect, useRef, useState } from "react";
import "./App.css";
import {
  API_BASE_URL,
  getApiErrorMessage,
  getInvoiceFileError,
  getInvoiceFileType,
  invoiceApi as axios,
  mapInvoiceFields,
  normalizeApiRecord,
  toFinancePayload,
  toInvoiceDocumentFormData,
  toInvoiceRecordPayload,
} from "./invoiceApi";

const invoiceFields = [
  { name: "invoiceNumber", label: "Invoice number", type: "text", required: true },
  { name: "invoiceDate", label: "Invoice date", type: "date", required: true },
  { name: "vendorName", label: "Vendor name", type: "text", required: true },
  { name: "vendorGstin", label: "Vendor GSTIN", type: "text" },
  { name: "customerName", label: "Customer name", type: "text", required: true },
  { name: "subtotal", label: "Subtotal", type: "number" },
  { name: "taxableAmount", label: "Taxable amount (optional)", type: "number" },
  { name: "cgst", label: "CGST", type: "number" },
  { name: "sgst", label: "SGST", type: "number" },
  { name: "igst", label: "IGST (optional)", type: "number" },
  { name: "taxRate", label: "GST rate % (optional)", type: "number" },
  { name: "taxRateType", label: "GST rate meaning (optional)", type: "select", options: [{ value: "", label: "Not specified" }, { value: "combined", label: "Combined GST rate" }, { value: "individual", label: "Individual component rate" }] },
  { name: "discount", label: "Discount (optional)", type: "number" },
  { name: "additionalCharges", label: "Additional charges (optional)", type: "number" },
  { name: "freight", label: "Freight / shipping (optional)", type: "number" },
  { name: "totalAmount", label: "Total amount", type: "number", required: true },
];

const sourceFieldByInput = {
  invoiceNumber: "invoice_number",
  invoiceDate: "invoice_date",
  vendorName: "vendor_name",
  vendorGstin: "vendor_gstin",
  customerName: "customer_name",
  subtotal: "subtotal",
  cgst: "cgst",
  sgst: "sgst",
  igst: "igst",
  totalAmount: "total_amount",
  taxableAmount: "taxable_amount",
  taxRate: "tax_rate",
  taxRateType: "tax_rate_type",
  discount: "discount",
  additionalCharges: "additional_charges",
  freight: "freight",
};

function getFieldReviewState(fieldName, value, analysis) {
  const sourceField = sourceFieldByInput[fieldName];
  const conflicts = (analysis?.conflicts || []).filter((conflict) => conflict.field === sourceField);
  if (conflicts.length) return { label: "Conflicting", kind: "conflict", source: `${conflicts.length} conflicting value${conflicts.length === 1 ? "" : "s"} across pages` };
  if (String(value ?? "").trim() === "") return { label: "Missing", kind: "missing", source: "No value extracted" };
  const source = analysis?.field_sources?.[sourceField];
  if (source?.low_confidence) return { label: "Uncertain", kind: "uncertain", source: `Source · page ${source.page_number} · low OCR confidence` };
  if (source) return { label: "Verified", kind: "verified", source: `Source · page ${source.page_number}` };
  return { label: "Uncertain", kind: "uncertain", source: "No OCR source page recorded" };
}

const navigation = [
  { id: "workspace", label: "Workspace", icon: "dashboard" },
  { id: "review", label: "Review Studio", icon: "review" },
  { id: "history", label: "Invoice History", icon: "history" },
  { id: "duplicates", label: "Duplicate Intelligence", icon: "duplicates" },
  { id: "audit", label: "Audit Trail", icon: "audit" },
];

const pageTitles = {
  workspace: "Workspace",
  review: "Review Studio",
  history: "Invoice History",
  duplicates: "Duplicate Intelligence",
  audit: "Audit Trail",
};

const numericFields = ["subtotal", "cgst", "sgst", "totalAmount", "taxableAmount", "taxRate", "discount", "additionalCharges", "freight"];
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
  if (String(values.subtotal ?? "").trim() === "" && String(values.taxableAmount ?? "").trim() === "") {
    errors.push("Subtotal or taxable amount is required.");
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

function safeCreateObjectUrl(file) {
  if (!file || typeof URL.createObjectURL !== "function") return "";
  try {
    return URL.createObjectURL(file);
  } catch {
    return "";
  }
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
    taxableAmount: ["Taxable amount"],
    taxRate: ["GST rate"],
    discount: ["Discount"],
    additionalCharges: ["Additional charges"],
    freight: ["Freight"],
  };
  return errors.find((error) => (matchers[fieldName] || []).some((label) => error.startsWith(label))) || "";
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
    intelligence: <><path d="M12 3.5v4m0 9v4M3.5 12h4m9 0h4M5.9 5.9l2.8 2.8m6.6 6.6 2.8 2.8m0-12.2-2.8 2.8m-6.6 6.6-2.8 2.8" /><circle cx="12" cy="12" r="4.1" /></>,
    duplicates: <><rect x="7" y="4" width="12" height="15" rx="2" /><path d="M5 8H4a1 1 0 0 0-1 1v11a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1v-1M10 9h6M10 13h6" /></>,
    audit: <><path d="M5 5.5h14M5 12h14M5 18.5h14" /><circle cx="3.5" cy="5.5" r=".6" fill="currentColor" /><circle cx="3.5" cy="12" r=".6" fill="currentColor" /><circle cx="3.5" cy="18.5" r=".6" fill="currentColor" /></>,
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

function InvoiceTable({ records, onOpen, onArchive, archivingInvoiceId, actionLabel = "Open", compact = false }) {
  if (records.length === 0) {
    return (
      <div className="empty-state compact-empty">
        <span className="empty-icon"><Icon name="empty" size={21} /></span>
        <h3>No saved invoices yet</h3>
        <p>Saved invoices from your database will appear here.</p>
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
                  <div className="table-row-actions">
                    <button className={`table-action ${actionLabel === "Review" ? "table-review-action" : ""}`} onClick={() => onOpen(record)} aria-label={`${actionLabel} ${record.editedInvoice.invoiceNumber || record.fileName}`}>
                      {actionLabel === "Review" && <span>{actionLabel}</span>}<Icon name="arrow" size={16} />
                    </button>
                    {onArchive && <button
                      type="button"
                      className="table-archive-action"
                      onClick={() => onArchive(record)}
                      disabled={archivingInvoiceId === record.id}
                      aria-label={`Archive ${record.editedInvoice.invoiceNumber || record.fileName}`}
                    >{archivingInvoiceId === record.id ? "Archiving…" : "Archive"}</button>}
                  </div>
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
  return <InvoiceWorkspace />;
}

function InvoiceWorkspace() {
  const [page, setPage] = useState("workspace");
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
  const [archivingInvoiceId, setArchivingInvoiceId] = useState(null);
  const [archiveFeedback, setArchiveFeedback] = useState(null);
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
  const [documentReviewing, setDocumentReviewing] = useState(false);
  const [documentReviewError, setDocumentReviewError] = useState("");
  const fileInputRef = useRef(null);
  const selectedPreviewRef = useRef(null);
  const recordPreviewUrls = useRef(new Set());
  const uploadInProgress = useRef(false);
  const saveInProgress = useRef(false);
  const submissionInProgress = useRef(false);
  const archiveInProgress = useRef(false);

  const activeRecord = records.find((record) => record.localKey === activeRecordId) || null;
  const activeErrors = activeRecord ? validateInvoice(activeRecord.editedInvoice) : [];

  const refreshDashboard = () => {
    setDashboardLoading(true);
    setDashboardError("");
    setDashboardReloadKey((current) => current + 1);
  };

  const refreshHistory = () => setHistoryReloadKey((current) => current + 1);

  const handleArchiveInvoice = async (record) => {
    if (!record?.id || archiveInProgress.current) return false;
    const invoiceLabel = record.editedInvoice?.invoiceNumber || `Invoice #${record.id}`;
    const confirmed = window.confirm(
      `Archive ${invoiceLabel}? It will leave active history and duplicate checks. Its audit history will be kept.`,
    );
    if (!confirmed) return false;

    archiveInProgress.current = true;
    setArchivingInvoiceId(record.id);
    setArchiveFeedback(null);
    try {
      await axios.delete(`/api/invoices/${record.id}`);
      setRecords((current) => current.filter((item) => item.id !== record.id));
      setRecentRecords((current) => current.filter((item) => item.id !== record.id));
      if (activeRecord?.id === record.id) {
        setActiveRecordId(null);
        setPage("history");
      }
      setArchiveFeedback({
        type: "success",
        message: `${invoiceLabel} was archived. Its audit history is still available.`,
      });
      setDatabaseAvailable(true);
      refreshDashboard();
      refreshHistory();
      setAuditReloadKey((current) => current + 1);
      return true;
    } catch (error) {
      setArchiveFeedback({
        type: "error",
        message: `Could not archive ${invoiceLabel}: ${getApiErrorMessage(error)}`,
      });
      return false;
    } finally {
      archiveInProgress.current = false;
      setArchivingInvoiceId(null);
    }
  };

  useEffect(() => {
    let cancelled = false;

    Promise.all([
      axios.get("/api/invoices/stats"),
      axios.get("/api/invoices", { params: { limit: 5, offset: 0 } }),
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
    const fileError = getInvoiceFileError(selectedFile);
    if (fileError) {
      if (selectedPreviewRef.current) URL.revokeObjectURL(selectedPreviewRef.current);
      selectedPreviewRef.current = null;
      setFilePreview("");
      setFile(null);
      setUploadError(fileError);
      return;
    }

    if (selectedPreviewRef.current) URL.revokeObjectURL(selectedPreviewRef.current);
    const preview = safeCreateObjectUrl(selectedFile);
    selectedPreviewRef.current = preview || null;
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
      setUploadError("Choose an invoice document before processing.");
      return;
    }

    uploadInProgress.current = true;
    setUploading(true);
    setUploadError("");
    const formData = new FormData();
    formData.append("file", file);

    try {
      const response = await axios.post("/api/invoice/upload", formData, { timeout: 300000 });
      const structured = response.data?.structured_invoice;
      if (!structured) throw new Error("The server did not return structured invoice data.");

      const recordPreview = safeCreateObjectUrl(file) || null;
      if (recordPreview) recordPreviewUrls.current.add(recordPreview);
      const record = {
        id: null,
        localKey: `draft-${globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`}`,
        sourceFile: file,
        sourceFilename: response.data.filename || file.name,
        fileName: response.data.filename || file.name,
        fileType: getInvoiceFileType(response.data.filename || file.name),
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
        documentReviewAccepted: false,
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
      documentReviewAccepted: false,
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
        ? await axios.put(`/api/invoices/${activeRecord.id}`, payload)
        : activeRecord.sourceFile
          ? await axios.post(
            "/api/invoices/with-document",
            toInvoiceDocumentFormData(payload, activeRecord.sourceFile),
            { headers: { "Idempotency-Key": activeRecord.localKey } },
          )
          : await axios.post("/api/invoices", payload, {
            headers: { "Idempotency-Key": activeRecord.localKey },
          });
      const persisted = normalizeApiRecord(response.data, {
        localKey,
        previewUrl: activeRecord.previewUrl,
        invoiceResponse: activeRecord.invoiceResponse,
        documentReviewAccepted: activeRecord.documentReviewAccepted,
      });
      const errors = validateInvoice(persisted.editedInvoice);
      const readyToSubmit = errors.length === 0 && persisted.validationStatus === "valid";
      updateRecord(localKey, {
        ...persisted,
        sourceFile: null,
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
        "/api/invoice/submit",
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
          const refreshed = await axios.get(`/api/invoices/${activeRecord.id}`);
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
        `/api/invoices/${activeRecord.id}/duplicate-review`,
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
          const refreshed = await axios.get(`/api/invoices/${activeRecord.id}`);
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

  const handleDocumentReviewAcknowledged = () => {
    if (!activeRecord?.id || documentReviewing) return;
    const analysis = activeRecord.invoiceResponse?.document_analysis;
    if (!analysis) return;
    setDocumentReviewing(true);
    setDocumentReviewError("");
    axios.post(`/api/invoices/${activeRecord.id}/document-review`, {
      page_count: analysis.page_count,
      pages_reviewed: (analysis.pages || []).map((page) => page.page_number),
      warning_count: (analysis.warnings || []).length,
      conflict_fields: (analysis.conflicts || []).map((conflict) => conflict.field),
      primary_copy_group_id: analysis.primary_copy_group_id || null,
    }).then(() => {
      updateRecord(activeRecord.localKey, { documentReviewAccepted: true });
      setAuditReloadKey((current) => current + 1);
    }).catch((error) => {
      setDocumentReviewError(getApiErrorMessage(error));
    }).finally(() => {
      setDocumentReviewing(false);
    });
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

  const pageTitle = pageTitles[page] || pageTitles.workspace;

  return (
    <div className="app-shell">
      {mobileNavOpen && <button className="sidebar-scrim" onClick={() => setMobileNavOpen(false)} aria-label="Close navigation" />}
      <aside className={`sidebar ${mobileNavOpen ? "sidebar-open" : ""}`}>
        <div className="brand-lockup">
          <span className="brand-mark" aria-hidden="true"><span>IF</span><i /></span>
          <span className="brand-copy"><strong className="brand-name">InvoiceFlow</strong><small>INTELLIGENCE</small></span>
          <button className="sidebar-close" onClick={() => setMobileNavOpen(false)} aria-label="Close menu"><Icon name="close" /></button>
        </div>
        <p className="brand-tagline">From document to decision.</p>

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
      </aside>

      <div className="main-shell">
        <header className="topbar">
          <button className="mobile-menu-button" onClick={() => setMobileNavOpen(true)} aria-label="Open navigation"><Icon name="menu" /></button>
          <div className="breadcrumbs"><span>Workspace</span><span className="breadcrumb-separator">/</span><strong>{pageTitle}</strong></div>
          <div className="topbar-right">
            <span className={`database-indicator ${databaseAvailable === false ? "storage-offline" : ""}`}><span />{databaseAvailable === null ? "Connecting to storage" : databaseAvailable ? "Database storage" : "Storage unavailable"}</span>
            <button className="topbar-quick-action" onClick={() => navigate("workspace")}><Icon name="upload" size={15} />New document</button>
          </div>
        </header>

        <main className="main-content">
          {archiveFeedback && (
            <div className={`archive-feedback archive-feedback-${archiveFeedback.type}`} role={archiveFeedback.type === "error" ? "alert" : "status"}>
              <span>{archiveFeedback.message}</span>
              <button type="button" onClick={() => setArchiveFeedback(null)} aria-label="Dismiss archive message">×</button>
            </div>
          )}
      {page === "workspace" && (
            <WorkspacePage
              records={recentRecords}
              stats={dashboardStats}
              loading={dashboardLoading}
              error={dashboardError}
              onNavigate={navigate}
              onOpenRecord={openRecord}
              onRetry={refreshDashboard}
              file={file}
              previewUrl={filePreview}
              isDragging={isDragging}
              uploading={uploading}
              uploadError={uploadError}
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
              documentReviewAccepted={activeRecord?.documentReviewAccepted}
              documentReviewing={documentReviewing}
              documentReviewError={documentReviewError}
              archiving={archivingInvoiceId === activeRecord?.id}
              onNavigate={navigate}
              onFieldChange={handleFieldChange}
              onSave={handleSaveChanges}
              onSubmit={handleSubmitToFinance}
              onReviewDuplicate={handleDuplicateReview}
              onAcknowledgeDocumentReview={handleDocumentReviewAcknowledged}
              onArchive={handleArchiveInvoice}
              onHistory={() => navigate("history")}
            />
          )}

          {page === "history" && (
            <HistoryPage reloadKey={historyReloadKey} archivingInvoiceId={archivingInvoiceId} onOpenRecord={openRecord} onArchive={handleArchiveInvoice} onNavigate={navigate} />
          )}
      {page === "duplicates" && (
        <DuplicateIntelligencePage reloadKey={historyReloadKey} onOpenRecord={openRecord} />
      )}
      {page === "audit" && (
        <AuditTrailPage reloadKey={auditReloadKey + historyReloadKey} />
      )}
        </main>
        <footer className="main-footer"><span>InvoiceFlow Intelligence</span><span>From document to decision.</span><span>Local processing · mock finance submission</span></footer>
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

function WorkspacePage({
  records, stats, loading, error, onNavigate, onOpenRecord, onRetry,
  file, previewUrl, isDragging, uploading, uploadError, fileInputRef,
  onFileInput, onBrowse, onDragEnter, onDragOver, onDragLeave, onDrop, onUpload,
}) {
  const statCards = [
    { label: "Invoices processed", value: stats?.total_invoices ?? "—", icon: "file", note: "Saved records" },
    { label: "Pending review", value: stats?.pending_review ?? "—", icon: "alert", note: "Validation needs attention" },
    { label: "Duplicate alerts", value: stats?.duplicate_alerts ?? "—", icon: "duplicates", note: "Possible and confirmed matches" },
    { label: "Sent to finance", value: stats?.submitted ?? "—", icon: "arrow", note: "Mock submission records" },
  ];

  return (
    <div className="page-view workspace-page">
      <PageHeading
        eyebrow="INVOICEFLOW INTELLIGENCE"
        title="Workspace"
        description="Process an invoice, check recent activity, and continue reviews from one place."
      />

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

      {error && <div className="inline-alert dashboard-alert" role="alert"><Icon name="alert" size={17} /><span>Workspace data could not be loaded: {error}</span><button className="text-button" onClick={onRetry}>Retry</button></div>}

      <InvoiceUploadPanel
        file={file}
        previewUrl={previewUrl}
        isDragging={isDragging}
        uploading={uploading}
        error={uploadError}
        fileInputRef={fileInputRef}
        onFileInput={onFileInput}
        onBrowse={onBrowse}
        onDragEnter={onDragEnter}
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        onUpload={onUpload}
      />

      <section className="panel recent-panel">
        <div className="panel-heading">
          <div><h2>Recent Invoices</h2><p>Latest saved invoices and their current status</p></div>
          <button className="quiet-button" onClick={() => onNavigate("history")}>View all invoices <Icon name="arrow" size={15} /></button>
        </div>
        {loading && records.length === 0 ? (
          <div className="loading-state"><span className="spinner spinner-dark" /><span>Loading invoice records…</span></div>
        ) : (
          <InvoiceTable records={records} onOpen={onOpenRecord} actionLabel="Review" compact />
        )}
      </section>

    </div>
  );
}

function InvoiceUploadPanel({
  file, previewUrl, isDragging, uploading, error, fileInputRef,
  onFileInput, onBrowse, onDragEnter, onDragOver, onDragLeave, onDrop, onUpload,
}) {
  return (
    <>
      <section className="panel upload-workspace">
        <div className="upload-intro"><span className="upload-intro-icon"><Icon name="upload" size={20} /></span><div><h2>Invoice document</h2><p>Upload a PDF or image to start the processing workflow.</p></div></div>
        <div
          className={`drop-zone ${isDragging ? "drop-zone-active" : ""} ${file ? "drop-zone-selected" : ""}`}
          onDragEnter={onDragEnter}
          onDragOver={onDragOver}
          onDragLeave={onDragLeave}
          onDrop={onDrop}
        >
          {file && getInvoiceFileType(file.name) === "PDF" ? (
            <div className="pdf-selected-preview" aria-label="PDF file information">
              {previewUrl ? <iframe src={`${previewUrl}#toolbar=0`} title={`Preview of ${file.name}`} /> : <span className="pdf-preview-icon"><Icon name="file" size={29} /></span>}
            </div>
          ) : file && previewUrl ? (
            <div className="selected-file-preview"><img src={previewUrl} alt={`Preview of ${file.name}`} /><div className="preview-scrim" /></div>
          ) : <span className="drop-icon"><Icon name="upload" size={23} /></span>}
          <div className="drop-content">
            <h3>{file ? "Document ready to process" : "Drag and drop your invoice here"}</h3>
            <p>{file ? `Confirm the selected ${getInvoiceFileType(file.name)} document, then continue to extraction.` : "or browse from your computer"}</p>
            <button type="button" className="button button-secondary browse-button" onClick={onBrowse} disabled={uploading}>Browse files</button>
            <input ref={fileInputRef} className="visually-hidden" type="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" onChange={onFileInput} aria-label="Choose invoice document" />
            <span className="supported-formats">Supported formats: PDF, PNG, JPG, JPEG · Maximum size: 20 MB</span>
          </div>
        </div>

        {file && (
          <div className="selected-file-row">
            <span className="file-type-icon"><Icon name="file" size={18} /></span>
            <div className="selected-file-copy"><strong>{file.name}</strong><span>{getInvoiceFileType(file.name)} · {formatFileSize(file.size)} · {getInvoiceFileType(file.name) === "PDF" ? "Page count after processing" : "Ready for processing"}</span></div>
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
    </>
  );
}

function DocumentPreview({ record, analysis }) {
  const pageNumbers = analysis?.pages?.map((page) => page.page_number) || [1];
  const defaultPage = analysis?.extraction_page_numbers?.[0] || pageNumbers[0] || 1;
  const [selectedPage, setSelectedPage] = useState(defaultPage);

  const activePage = analysis?.pages?.find((page) => page.page_number === selectedPage);
  const isPdf = (record.fileType || getInvoiceFileType(record.fileName)) === "PDF";
  const pageIndex = Math.max(0, pageNumbers.indexOf(selectedPage));

  return (
    <>
      <div className="document-viewer" aria-label="Document preview">
        {record.previewUrl && isPdf ? (
          <iframe
            key={`${record.localKey}-${selectedPage}`}
            className="document-pdf-frame"
            src={`${record.previewUrl}#page=${selectedPage}&view=FitH&toolbar=0`}
            title={`${record.fileName}, page ${selectedPage}`}
          />
        ) : record.previewUrl ? (
          <img src={record.previewUrl} alt={`Uploaded invoice ${record.fileName}`} />
        ) : (
          <div className="document-unavailable">
            <span className="empty-icon"><Icon name="file" size={22} /></span>
            <strong>{record.documentAvailable ? "Original document stored privately" : isPdf ? "PDF processed for review" : "Image preview unavailable"}</strong>
            <p>{record.documentAvailable ? "Open the stored original." : isPdf ? "The original PDF is not retained in invoice history. Page analysis and extracted values remain available in this session." : "Saved history records contain invoice fields and statuses, without the source image."}</p>
            {record.documentAvailable && record.id && (
              <a
                className="button button-secondary document-download-link"
                href={`${API_BASE_URL}/api/invoices/${record.id}/document`}
                target="_blank"
                rel="noopener noreferrer"
              >
                Open original document
              </a>
            )}
          </div>
        )}
      </div>
      <div className="document-preview-toolbar">
        <div className="preview-page-state">
          <strong>Page {selectedPage} of {analysis?.page_count || 1}</strong>
          <span>{activePage ? `${documentTypeLabels[activePage.document_type] || "Unknown page"} · ${activePage.copy_type === "unspecified" ? "copy type not labeled" : `${activePage.copy_type} copy`}` : "Invoice page"}</span>
        </div>
        <div className="preview-page-controls">
          <button type="button" className="icon-button" onClick={() => setSelectedPage(pageNumbers[Math.max(0, pageIndex - 1)])} disabled={pageIndex === 0} aria-label="Previous document page">‹</button>
          <label className="visually-hidden" htmlFor="document-preview-page">Select document page</label>
          <select id="document-preview-page" aria-label="Select document page" value={selectedPage} onChange={(event) => setSelectedPage(Number(event.target.value))}>
            {pageNumbers.map((pageNumber) => <option key={pageNumber} value={pageNumber}>Page {pageNumber}</option>)}
          </select>
          <button type="button" className="icon-button" onClick={() => setSelectedPage(pageNumbers[Math.min(pageNumbers.length - 1, pageIndex + 1)])} disabled={pageIndex >= pageNumbers.length - 1} aria-label="Next document page">›</button>
        </div>
      </div>
    </>
  );
}

function ReviewPage({
  record, errors, submitting, saving, isSubmittingRecord, duplicateReviewing,
  duplicateReviewError, documentReviewAccepted, documentReviewing, documentReviewError, archiving, onNavigate, onFieldChange, onSave,
  onSubmit, onReviewDuplicate, onAcknowledgeDocumentReview, onArchive, onHistory,
}) {
  if (!record) {
    return (
      <div className="page-view review-page">
        <PageHeading eyebrow="Document workspace" title="Invoice review" description="Review extracted information and prepare an invoice for finance." />
        <section className="panel empty-state page-empty-state">
          <span className="empty-icon"><Icon name="empty" size={23} /></span>
          <h2>No invoice selected</h2>
          <p>Upload an invoice document to begin reviewing its extracted details.</p>
          <button className="button button-primary" onClick={() => onNavigate("workspace")}><Icon name="upload" size={16} />Upload invoice</button>
          <button className="text-button" onClick={onHistory}>View session history <Icon name="arrow" size={15} /></button>
        </section>
      </div>
    );
  }

  const fileType = record.fileType || getInvoiceFileType(record.fileName);
  const status = getRecordStatus(record);
  const saved = Boolean(record.savedInvoice && !record.isDirty && record.id);
  const validationIssues = errors.length > 0
    ? errors
    : !record.isDirty ? record.validationIssues : [];
  const hasValidationIssues = validationIssues.length > 0 || (!record.isDirty && record.validationStatus === "needs_review");
  const extractionIssues = record.invoiceResponse?.validation?.issues || [];
  const financialIntegrity = record.financialIntegrity || record.invoiceResponse?.validation?.financial_integrity;
  const analysis = record.invoiceResponse?.document_analysis;
  const duplicateBlocked = record.duplicateStatus === "confirmed_duplicate"
    || (record.duplicateStatus === "possible_duplicate" && record.duplicateReviewDecision !== "not_duplicate");
  const documentReviewBlocked = record.invoiceResponse?.document_analysis?.review_required && !documentReviewAccepted;
  const fieldGroups = [
    { title: "Invoice identity", names: ["invoiceNumber", "invoiceDate"] },
    { title: "Parties", names: ["vendorName", "vendorGstin", "customerName"] },
    { title: "Tax breakdown", names: ["subtotal", "taxableAmount", "cgst", "sgst", "igst", "taxRate", "taxRateType"] },
    { title: "Adjustments", names: ["discount", "additionalCharges", "freight"] },
    { title: "Amount due", names: ["totalAmount"] },
  ];

  return (
    <div className="page-view review-page">
      <PageHeading
        eyebrow="Document workspace"
        title="Invoice review"
        description="Verify the extracted values, resolve any issues, then submit the corrected invoice."
        action={<div className="review-heading-actions">
          {record.id && <button className="button button-archive" type="button" onClick={() => onArchive(record)} disabled={archiving || saving || submitting || record.submissionInProgress}>{archiving ? "Archiving…" : "Archive invoice"}</button>}
          <button className="button button-secondary" onClick={() => onNavigate("workspace")}><Icon name="upload" size={16} />New invoice</button>
        </div>}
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
          <div className="panel-heading document-panel-heading"><div><h2>Source document</h2><p>{analysis?.page_count || 1} page{analysis?.page_count === 1 ? "" : "s"} · uploaded {formatTimestamp(record.uploadedAt)}</p></div><span className="document-type">{fileType}</span></div>
          <DocumentPreview key={record.localKey} record={record} analysis={analysis} />
          <DocumentAnalysisPanel
            analysis={analysis}
            acknowledged={documentReviewAccepted}
            reviewing={documentReviewing}
            error={documentReviewError}
            canAcknowledge={Boolean(record.id)}
            showAcknowledgement
            onAcknowledge={onAcknowledgeDocumentReview}
          />
          <div className="document-file-meta"><span className="file-type-icon"><Icon name="file" size={16} /></span><div><strong>{record.fileName}</strong><span>{record.previewUrl ? "Preview available in this session" : record.documentAvailable ? "Original document is stored locally." : "Original upload is not retained in invoice history"}</span></div></div>
          {Array.isArray(record.invoiceResponse?.extracted_text) && record.invoiceResponse.extracted_text.length > 0 && (
            <details className="ocr-details">
              <summary>View extracted OCR text <span>{record.invoiceResponse.extracted_text.length} lines</span></summary>
              <div className="ocr-text">{record.invoiceResponse.extracted_text.map((line, index) => <p key={`${index}-${line.text}`}>{line.text}</p>)}</div>
            </details>
          )}
        </section>

        <section className="panel form-panel">
          <div className="form-panel-heading"><div><h2>Invoice details</h2><p>Check every field against the source document.</p></div><div className={`validation-summary ${hasValidationIssues ? "validation-summary-warning" : "validation-summary-success"}`}><span className="validation-summary-icon"><Icon name={hasValidationIssues ? "alert" : "check"} size={15} /></span><span><strong>{hasValidationIssues ? "Needs review" : saved ? "Validated" : "No issues found"}</strong><small>{hasValidationIssues ? `${validationIssues.length || 1} ${validationIssues.length === 1 ? "issue" : "issues"}` : saved ? "Ready for finance" : "Save to confirm"}</small></span></div></div>

          <div className="field-review-legend" aria-label="Field evidence legend"><span className="evidence-verified">Verified</span><span className="evidence-uncertain">Uncertain</span><span className="evidence-missing">Missing</span><span className="evidence-conflict">Conflicting</span></div>
          {fieldGroups.map((group) => (
            <fieldset className="form-field-section" key={group.title}>
              <legend>{group.title}</legend>
              <div className="form-fields">
                {group.names.map((name) => {
                  const field = invoiceFields.find((item) => item.name === name);
                  const fieldError = fieldErrorFor(field.name, errors);
                  const reviewState = getFieldReviewState(field.name, record.editedInvoice[field.name], analysis);
                  return (
                    <div className={`field-group field-state-${reviewState.kind} ${fieldError ? "field-group-error" : ""}`} key={field.name}>
                      <div className="field-label-row"><label htmlFor={field.name}>{field.label}{field.required && <span className="required-star"> *</span>}</label><span className={`field-state-badge evidence-${reviewState.kind}`}>{reviewState.label}</span></div>
                      {field.type === "select" ? (
                        <select id={field.name} name={field.name} value={record.editedInvoice[field.name]} onChange={onFieldChange} aria-invalid={Boolean(fieldError)} disabled={submitting || Boolean(record.submissionResult)}>
                          {field.options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                        </select>
                      ) : (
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
                      )}
                      <span className="field-source-copy">{reviewState.source}</span>
                      {fieldError && <span className="field-error" id={`${field.name}-error`}>{fieldError}</span>}
                    </div>
                  );
                })}
              </div>
            </fieldset>
          ))}

          <section className="financial-integrity panel-subsection" aria-labelledby="financial-integrity-title">
            <div className="financial-integrity-heading">
              <div><h3 id="financial-integrity-title">Financial Integrity Checks</h3><p>Arithmetic review · ₹{Number(financialIntegrity?.tolerance ?? 1).toFixed(2)} tolerance</p></div>
              <span className={`integrity-status integrity-${(financialIntegrity?.status || "NOT_CHECKED").toLowerCase()}`}>{financialIntegrity?.status || "NOT_CHECKED"}</span>
            </div>
            <div className="integrity-counts"><span>{financialIntegrity?.passed || 0} passed</span><span>{financialIntegrity?.warnings || 0} warnings</span><span>{financialIntegrity?.failed || 0} failed</span></div>
            {record.isDirty && <p className="integrity-stale-note">Save changes to refresh these checks.</p>}
            <ul className="integrity-check-list">
              {(financialIntegrity?.checks || []).map((check, index) => <li key={`${check.check_name}-${index}`} className={`integrity-check integrity-${check.status.toLowerCase()}`}>
                <div><strong>{check.check_name}</strong><span>{check.explanation}</span></div>
                <div className="integrity-amounts">{check.expected_amount != null && <span>Expected {formatCurrency(check.expected_amount)}</span>}{check.actual_amount != null && <span>Actual {formatCurrency(check.actual_amount)}</span>}</div>
                <b>{check.status.replace("_", " ")}</b>
              </li>)}
              {!financialIntegrity?.checks?.length && <li className="integrity-empty">Checks will appear when this invoice is saved.</li>}
            </ul>
            {record.editedInvoice.lineItems?.length > 0 && <details className="integrity-line-items"><summary>Extracted line items · {record.editedInvoice.lineItems.length}</summary><ul>{record.editedInvoice.lineItems.map((item, index) => <li key={`${item.description || "line"}-${index}`}>{item.description || `Line ${index + 1}`} · Qty {item.quantity ?? "—"} × {formatCurrency(item.unit_price)} · {formatCurrency(item.amount)}</li>)}</ul></details>}
          </section>

          <div className={`validation-issues ${hasValidationIssues ? "has-issues" : ""}`} aria-live="polite">
            <div className="validation-issues-heading"><div className="validation-issues-icon"><Icon name={hasValidationIssues ? "alert" : "check"} size={16} /></div><div><strong>{hasValidationIssues ? "Review required fields" : "Validation checks"}</strong><span>{hasValidationIssues ? `${validationIssues.length || 1} issue${validationIssues.length === 1 ? "" : "s"} need attention` : "Required fields, amount totals, date, and GSTIN"}</span></div></div>
            {validationIssues.length > 0 && <ul>{validationIssues.map((message) => <li key={message}>{message}</li>)}</ul>}
            {!hasValidationIssues && extractionIssues.length > 0 && <p className="original-extraction-note">The original OCR result reported {extractionIssues.length} issue{extractionIssues.length === 1 ? "" : "s"}. The corrected values now pass the current checks.</p>}
          </div>

          <div className="form-actions">
            <button className="button button-secondary" onClick={onSave} disabled={submitting || saving || record.submissionStatus === "submitted"}>{saving ? <><span className="spinner spinner-dark" />Saving…</> : saved ? <><Icon name="check" size={16} />Changes saved</> : "Save changes"}</button>
            <button className="button button-primary" onClick={onSubmit} disabled={!saved || errors.length > 0 || duplicateBlocked || documentReviewBlocked || record.submissionInProgress || submitting || saving || record.submissionStatus === "submitted"}>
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

    </div>
  );
}

const documentTypeLabels = {
  tax_invoice: "Tax invoice",
  credit_note: "Credit note",
  debit_note: "Debit note",
  eway_bill: "E-way bill",
  purchase_order: "Purchase order",
  delivery_challan: "Delivery challan",
  supporting_document: "Supporting document",
  unknown_or_unreadable: "Unknown or unreadable",
};

function DocumentAnalysisPanel({ analysis, acknowledged, reviewing, error, canAcknowledge, onAcknowledge, showAcknowledgement = false }) {
  if (!analysis) return null;
  const primaryCopyGroup = analysis.primary_copy_group_id;
  const copyCount = analysis.copy_groups?.length || 0;
  return (
    <section className={`document-analysis ${analysis.review_required ? "document-analysis-review" : ""}`} aria-label="Document analysis">
      <div className="document-analysis-heading">
        <strong>Document analysis</strong>
        <span>{analysis.page_count} page{analysis.page_count === 1 ? "" : "s"} · {copyCount} invoice copy group{copyCount === 1 ? "" : "s"} · {(analysis.supporting_documents || []).length} supporting</span>
      </div>
      <div className="document-page-list">
        {(analysis.pages || []).map((page) => (
          <div className="document-page-row" key={page.page_number}>
            <span className="document-page-number">Page {page.page_number}</span>
            <span className="document-page-description">
              <strong>{page.candidate_type ? "Ambiguous · possible invoice" : documentTypeLabels[page.document_type] || "Unknown page"}</strong>
              <small>{page.copy_type !== "unspecified" ? `${page.copy_type} copy` : page.copy_group_id ? "Invoice copy" : "Supporting page"} · OCR {Math.round((page.ocr_confidence || 0) * 100)}%</small>
            </span>
            {page.copy_group_id === primaryCopyGroup && <span className="primary-copy-badge">Best copy</span>}
            {page.classification_evidence && <details className="classification-evidence"><summary>Evidence</summary><span>{page.classification_evidence.reason}</span>{page.classification_evidence.invoice_signals?.length > 0 && <span>Invoice cues · {page.classification_evidence.invoice_signals.join(", ")}</span>}{page.classification_evidence.eway_bill_signals?.length > 0 && <span>E-way cues · {page.classification_evidence.eway_bill_signals.join(", ")}</span>}</details>}
          </div>
        ))}
      </div>
      {(analysis.copy_groups || []).length > 0 && (
        <div className="document-copy-groups">
          <strong>Grouped invoice copies</strong>
          {analysis.copy_groups.map((group) => (
            <span key={group.copy_group_id}>
              {group.copy_type === "unspecified" ? "Unlabelled copy" : `${group.copy_type} copy`}: page{group.page_numbers.length === 1 ? "" : "s"} {group.page_numbers.join(", ")}{group.copy_group_id === primaryCopyGroup ? " · selected for extraction" : ""}
            </span>
          ))}
        </div>
      )}
      {(analysis.supporting_documents || []).length > 0 && (
        <div className="document-supporting-list">
          <strong>Supporting pages</strong>
          {analysis.supporting_documents.map((page) => (
            <span key={page.page_number}>Page {page.page_number}: {documentTypeLabels[page.document_type] || page.document_type}{page.eway_bill_number ? ` · E-way bill ${page.eway_bill_number}` : ""}{page.vehicle_number ? ` · Vehicle ${page.vehicle_number}` : ""}{page.transport_document_number ? ` · Transport document ${page.transport_document_number}` : ""}{page.transporter_name ? ` · ${page.transporter_name}` : ""}</span>
          ))}
        </div>
      )}
      {analysis.field_sources && Object.keys(analysis.field_sources).length > 0 && (
        <details className="document-field-sources">
          <summary>Field source pages</summary>
          {Object.entries(analysis.field_sources).map(([field, source]) => (
            <span key={field}>{field.replaceAll("_", " ")}: page {source.page_number}{source.low_confidence ? " · low confidence" : ""}</span>
          ))}
        </details>
      )}
      {(analysis.conflicts || []).length > 0 && (
        <div className="document-conflicts" role="alert">
          <strong>Conflicting copy details</strong>
          {analysis.conflicts.map((conflict) => (
            <span key={conflict.field}>{conflict.field.replaceAll("_", " ")}: {conflict.values.map((item) => `${item.value} (page ${item.page_numbers.join(", ")})`).join("; ")}</span>
          ))}
        </div>
      )}
      {(analysis.warnings || []).length > 0 && (
        <ul className="document-analysis-warnings">
          {analysis.warnings.map((warning) => <li key={warning}>{warning}</li>)}
        </ul>
      )}
      {analysis.review_required && showAcknowledgement && (
        <>
          {canAcknowledge ? (
            <button type="button" className="document-review-acknowledge" onClick={onAcknowledge} disabled={acknowledged || reviewing}>
              {reviewing ? "Recording review…" : acknowledged ? "Document review acknowledged" : "I reviewed the pages and warnings"}
            </button>
          ) : <p className="document-review-save-note">Save this invoice to record your review acknowledgment.</p>}
          {error && <p className="document-review-error" role="alert">Could not record review: {error}</p>}
        </>
      )}
    </section>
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
      axios.get(`/api/invoices/${invoiceId}/audit`)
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

function DuplicateIntelligencePage({ reloadKey, onOpenRecord }) {
  const [matches, setMatches] = useState({ possible: [], confirmed: [] });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      axios.get("/api/invoices", { params: { duplicate_status: "possible_duplicate", limit: 100, offset: 0 } }),
      axios.get("/api/invoices", { params: { duplicate_status: "confirmed_duplicate", limit: 100, offset: 0 } }),
    ]).then(([possibleResponse, confirmedResponse]) => {
      if (!cancelled) {
        setError("");
        setMatches({
          possible: possibleResponse.data.items.map((item) => normalizeApiRecord(item)),
          confirmed: confirmedResponse.data.items.map((item) => normalizeApiRecord(item)),
        });
      }
    }).catch((requestError) => {
      if (!cancelled) setError(getApiErrorMessage(requestError));
    }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [reloadKey]);

  const allMatches = [...matches.confirmed, ...matches.possible];
  const filteredMatches = allMatches.filter((record) => {
    if (filter !== "all" && record.duplicateStatus !== filter) return false;
    const query = search.trim().toLowerCase();
    return !query || `${record.editedInvoice.invoiceNumber} ${record.editedInvoice.vendorName}`.toLowerCase().includes(query);
  });

  return (
    <div className="page-view duplicates-page">
      <PageHeading eyebrow="IDENTITY MATCHES" title="Duplicate Intelligence" description="Review invoice identity matches from the existing duplicate detection rules." />
      <section className="panel duplicate-intelligence-panel">
        <div className="panel-heading"><div><h2>Identity review queue</h2><p>Compare invoice number, vendor, GSTIN, and saved match evidence</p></div></div>
        <div className="duplicate-intelligence-controls">
          <label className="history-search"><Icon name="search" size={17} /><input aria-label="Search duplicate invoices" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search invoice number or vendor" /></label>
          <label className="filter-select-label"><span>Match status</span><select value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">All matches</option><option value="possible_duplicate">Possible</option><option value="confirmed_duplicate">Confirmed</option></select></label>
        </div>
        {error ? <div className="history-feedback history-error" role="alert"><h3>Duplicate matches are unavailable</h3><p>{error}</p></div> : loading ? <div className="loading-state"><span className="spinner spinner-dark" /><span>Loading duplicate matches…</span></div> : filteredMatches.length ? (
          <div className="duplicate-intelligence-list">
            {filteredMatches.map((record) => (
              <article className={`duplicate-intelligence-record ${record.duplicateStatus === "confirmed_duplicate" ? "is-confirmed" : "is-possible"}`} key={record.id}>
                <header><div><span className="record-overline">INVOICE RECORD #{record.id}</span><h3>{record.editedInvoice.invoiceNumber || "Invoice number unavailable"}</h3></div><DuplicateStatusBadge record={record} /></header>
                <div className="duplicate-identity-grid">
                  <div><span>Vendor</span><strong>{record.editedInvoice.vendorName || "—"}</strong></div>
                  <div><span>Vendor GSTIN</span><strong>{record.editedInvoice.vendorGstin || "Unavailable"}</strong></div>
                  <div><span>Invoice date</span><strong>{formatDate(record.editedInvoice.invoiceDate)}</strong></div>
                  <div><span>Amount</span><strong>{formatCurrency(record.editedInvoice.totalAmount)}</strong></div>
                </div>
                {record.duplicateMatches?.length ? <div className="duplicate-comparison-list"><strong>Matched saved records</strong>{record.duplicateMatches.map((match) => {
                  const invoiceNumberMatches = Boolean(record.editedInvoice.invoiceNumber && match.invoice_number && record.editedInvoice.invoiceNumber.trim().toUpperCase() === match.invoice_number.trim().toUpperCase());
                  const gstinMatches = Boolean(record.editedInvoice.vendorGstin && match.vendor_gstin && record.editedInvoice.vendorGstin.replaceAll(" ", "").toUpperCase() === match.vendor_gstin.replaceAll(" ", "").toUpperCase());
                  return <article key={match.invoice_id}><div><span>Invoice #{match.invoice_id}</span><strong>{match.invoice_number || "Number unavailable"}</strong></div><div><span>Vendor</span><strong>{match.vendor_name || "—"}</strong></div><div><span>GSTIN</span><strong>{match.vendor_gstin || "Unavailable"}</strong></div><div className="comparison-evidence"><span>Identity comparison</span><strong><i className={invoiceNumberMatches ? "comparison-match" : "comparison-different"}>Invoice number {invoiceNumberMatches ? "matches" : "differs"}</i><i className={gstinMatches ? "comparison-match" : "comparison-different"}>Vendor GSTIN {gstinMatches ? "matches" : "differs or is unavailable"}</i></strong><span>Detection evidence</span><strong>{match.evidence.join(" · ").replaceAll("_", " ") || "No evidence details"}</strong></div></article>;
                })}</div> : <p className="empty-inline">No matched record details were returned.</p>}
                <footer><span>{record.duplicateReviewDecision === "not_duplicate" ? `Reviewed as distinct · ${record.duplicateReviewReason || "Reason recorded"}` : record.duplicateStatus === "confirmed_duplicate" ? "Confirmed match · finance submission blocked" : "Possible match · review needed before submission"}</span><button className="button button-secondary" onClick={() => onOpenRecord(record)}>Open review <Icon name="arrow" size={14} /></button></footer>
              </article>
            ))}
          </div>
        ) : <div className="history-feedback"><span className="empty-icon"><Icon name="check" size={21} /></span><h3>No duplicate matches</h3><p>{search || filter !== "all" ? "No saved records match the current search and status filter." : "No possible or confirmed duplicate records are currently flagged."}</p></div>}
      </section>
    </div>
  );
}

function AuditTrailPage({ reloadKey }) {
  const [records, setRecords] = useState([]);
  const [selectedId, setSelectedId] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    axios.get("/api/invoices", { params: { include_archived: true, limit: 100, offset: 0 } })
      .then((response) => {
        if (cancelled) return;
        setError("");
        const items = response.data.items.map((item) => normalizeApiRecord(item));
        setRecords(items);
        setSelectedId((current) => items.some((item) => String(item.id) === String(current)) ? current : String(items[0]?.id || ""));
      })
      .catch((requestError) => { if (!cancelled) setError(getApiErrorMessage(requestError)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [reloadKey]);

  const selectedRecord = records.find((record) => String(record.id) === String(selectedId));

  return (
    <div className="page-view audit-page">
      <PageHeading eyebrow="APPEND-ONLY EVENT LOG" title="Audit Trail" description="Inspect recorded invoice creation, field changes, duplicate reviews, document acknowledgments, and finance attempts." />
      <section className="panel audit-selection-panel">
        <div><strong>Invoice record</strong><span>Events are loaded from the existing per-invoice audit endpoint.</span></div>
        <label htmlFor="audit-invoice-select">Select invoice</label>
        <select id="audit-invoice-select" value={selectedId} onChange={(event) => setSelectedId(event.target.value)} disabled={loading || records.length === 0}>
          {records.length === 0 && <option value="">No saved invoices</option>}
          {records.map((record) => <option key={record.id} value={record.id}>{record.editedInvoice.invoiceNumber || `Invoice ${record.id}`} · {record.editedInvoice.vendorName || "Vendor unavailable"}{record.archivedAt ? " · Archived" : ""}</option>)}
        </select>
      </section>
      {error ? <div className="inline-alert" role="alert"><Icon name="alert" size={17} /><span>{error}</span></div> : loading ? <div className="loading-state"><span className="spinner spinner-dark" /><span>Loading invoice records…</span></div> : selectedRecord ? <InvoiceActivityTimeline invoiceId={selectedRecord.id} reloadKey={reloadKey} /> : <section className="panel empty-state page-empty-state"><span className="empty-icon"><Icon name="audit" size={23} /></span><h2>No audit events yet</h2><p>Save an invoice to create its first recorded activity event.</p></section>}
    </div>
  );
}

function HistoryPage({ reloadKey, archivingInvoiceId, onOpenRecord, onArchive, onNavigate }) {
  const limit = 10;
  const [search, setSearch] = useState("");
  const [validationFilter, setValidationFilter] = useState("");
  const [submissionFilter, setSubmissionFilter] = useState("");
  const [duplicateFilter, setDuplicateFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState({ items: [], total: 0 });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [retryCount, setRetryCount] = useState(0);
  const hasLoadedRef = useRef(false);

  const archiveAndRemove = async (record) => {
    if (await onArchive(record)) {
      setResult((current) => ({
        ...current,
        items: current.items.filter((item) => item.id !== record.id),
        total: Math.max(0, current.total - 1),
      }));
      if (result.items.length === 1 && offset > 0) {
        setOffset((current) => Math.max(0, current - limit));
      }
    }
  };

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setLoading(!hasLoadedRef.current);
      setError("");
      const params = { limit, offset };
      if (search.trim()) params.q = search.trim();
      if (validationFilter) params.validation_status = validationFilter;
      if (submissionFilter) params.submission_status = submissionFilter;
      if (duplicateFilter) params.duplicate_status = duplicateFilter;

      try {
        const response = await axios.get("/api/invoices", { params });
        if (!cancelled) {
          setResult({ ...response.data, items: response.data.items.map((invoice) => normalizeApiRecord(invoice)) });
          hasLoadedRef.current = true;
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
  }, [search, validationFilter, submissionFilter, duplicateFilter, offset, reloadKey, retryCount]);

  const hasFilters = Boolean(search || validationFilter || submissionFilter || duplicateFilter);
  const pageNumber = Math.floor(offset / limit) + 1;
  const pageCount = Math.max(1, Math.ceil(result.total / limit));

  return (
    <div className="page-view history-page">
      <PageHeading eyebrow="Workspace records" title="Invoice history" description="Search, filter, and review invoices saved in the database." action={<button className="button button-primary" onClick={() => onNavigate("workspace")}><Icon name="upload" size={16} />Upload invoice</button>} />
      <section className="panel history-panel">
        <div className="panel-heading history-panel-heading"><div><h2>Saved invoices</h2><p>{loading ? "Loading database records…" : `${result.total} invoice${result.total === 1 ? "" : "s"} found`}</p></div><span className="database-tag">SQLITE DATABASE</span></div>
        <div className="history-controls">
          <label className="history-search"><Icon name="search" size={17} /><input value={search} onChange={(event) => { setSearch(event.target.value); setOffset(0); }} placeholder="Search invoice number or vendor" aria-label="Search invoice number or vendor" /></label>
          <label className="filter-select-label"><span>Validation</span><select value={validationFilter} onChange={(event) => { setValidationFilter(event.target.value); setOffset(0); }}><option value="">All statuses</option><option value="valid">Validated</option><option value="needs_review">Needs review</option></select></label>
          <label className="filter-select-label"><span>Finance</span><select value={submissionFilter} onChange={(event) => { setSubmissionFilter(event.target.value); setOffset(0); }}><option value="">All statuses</option><option value="not_submitted">Not submitted</option><option value="submitted">Submitted</option></select></label>
          <label className="filter-select-label"><span>Duplicates</span><select value={duplicateFilter} onChange={(event) => { setDuplicateFilter(event.target.value); setOffset(0); }}><option value="">All statuses</option><option value="no_duplicate">No match</option><option value="possible_duplicate">Possible</option><option value="confirmed_duplicate">Confirmed</option></select></label>
        </div>
        {error ? (
          <div className="history-feedback history-error" role="alert"><span className="empty-icon"><Icon name="alert" size={21} /></span><h3>Invoice history is unavailable</h3><p>{error}</p><button className="button button-secondary" onClick={() => setRetryCount((current) => current + 1)}>Try again</button></div>
        ) : loading ? (
          <div className="loading-state"><span className="spinner spinner-dark" /><span>Loading invoice history…</span></div>
        ) : result.items.length > 0 ? (
          <>
            <InvoiceTable records={result.items} onOpen={onOpenRecord} onArchive={archiveAndRemove} archivingInvoiceId={archivingInvoiceId} />
            <div className="pagination-bar"><span>Showing {offset + 1}–{Math.min(offset + result.items.length, result.total)} of {result.total}</span><div><button className="button button-secondary" onClick={() => setOffset(Math.max(0, offset - limit))} disabled={offset === 0}>Previous</button><span className="page-count">Page {pageNumber} of {pageCount}</span><button className="button button-secondary" onClick={() => setOffset(offset + limit)} disabled={offset + limit >= result.total}>Next</button></div></div>
          </>
        ) : hasFilters ? (
          <div className="history-feedback"><span className="empty-icon"><Icon name="search" size={21} /></span><h3>No matching invoices</h3><p>Try another invoice number, vendor, or status filter.</p><button className="text-button" onClick={() => { setSearch(""); setValidationFilter(""); setSubmissionFilter(""); setDuplicateFilter(""); setOffset(0); }}>Clear filters</button></div>
        ) : (
          <div className="empty-state history-empty">
            <span className="empty-icon"><Icon name="history" size={23} /></span>
            <h3>No saved invoices yet</h3>
            <p>Once you process and save an invoice, its details and status will be stored here.</p>
            <button className="button button-secondary" onClick={() => onNavigate("workspace")}><Icon name="upload" size={16} />Upload an invoice</button>
          </div>
        )}
      </section>
    </div>
  );
}

export default App;
