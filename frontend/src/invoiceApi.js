import axios from "axios";

function normalizeApiBaseUrl(url) {
  const trimmedUrl = url?.trim();
  if (!trimmedUrl) return "";
  return trimmedUrl.replace(/\/+$/, "").replace(/\/api$/i, "");
}

export function resolveApiBaseUrl(configuredUrl, isProduction, sameOriginUrl = "") {
  const baseUrl = normalizeApiBaseUrl(configuredUrl);
  if (isProduction) {
    if (!baseUrl) {
      throw new Error("VITE_API_BASE_URL must be set for production builds.");
    }
    return baseUrl;
  }
  return normalizeApiBaseUrl(sameOriginUrl);
}

export const API_BASE_URL = resolveApiBaseUrl(
  import.meta.env.VITE_API_BASE_URL,
  import.meta.env.PROD,
  typeof window === "undefined" ? "" : window.location.origin,
);
export const MAX_UPLOAD_SIZE_BYTES = 20 * 1024 * 1024;

const api = axios.create({ baseURL: API_BASE_URL });

export function getInvoiceFileType(filename) {
  const extension = String(filename || "").split(".").pop()?.toLowerCase();
  if (extension === "pdf") return "PDF";
  if (extension === "png") return "PNG";
  if (extension === "jpg" || extension === "jpeg") return extension.toUpperCase();
  return "FILE";
}

export function getInvoiceFileError(file) {
  if (!file || file.size === 0) return "This file is empty. Choose a PDF, PNG, JPG, or JPEG invoice with content.";
  const fileType = getInvoiceFileType(file?.name);
  if (!["PDF", "PNG", "JPG", "JPEG"].includes(fileType)) {
    return "This file type is not supported. Choose a PDF, PNG, JPG, or JPEG invoice.";
  }
  if (file.size > MAX_UPLOAD_SIZE_BYTES) {
    return "This file is larger than the 20 MB upload limit.";
  }

  const acceptedMimeTypes = {
    PDF: ["application/pdf", "application/octet-stream"],
    PNG: ["image/png", "application/octet-stream"],
    JPG: ["image/jpeg", "image/jpg", "image/pjpeg", "application/octet-stream"],
    JPEG: ["image/jpeg", "image/jpg", "image/pjpeg", "application/octet-stream"],
  };
  if (file.type && !acceptedMimeTypes[fileType].includes(file.type.toLowerCase())) {
    return "The selected file type does not match its extension. Choose a valid PDF, PNG, JPG, or JPEG file.";
  }
  return "";
}

export function mapInvoiceFields(invoice) {
  return {
    invoiceNumber: invoice.invoice_number ?? "",
    invoiceDate: invoice.invoice_date ?? "",
    vendorName: invoice.vendor_name ?? "",
    vendorGstin: invoice.vendor_gstin ?? "",
    customerName: invoice.customer_name ?? "",
    subtotal: invoice.subtotal == null ? "" : String(invoice.subtotal),
    taxableAmount: invoice.taxable_amount == null ? "" : String(invoice.taxable_amount),
    cgst: invoice.cgst == null ? "" : String(invoice.cgst),
    sgst: invoice.sgst == null ? "" : String(invoice.sgst),
    igst: invoice.igst == null ? "" : String(invoice.igst),
    totalAmount: invoice.total_amount == null ? "" : String(invoice.total_amount),
    discount: invoice.discount == null ? "" : String(invoice.discount),
    additionalCharges: invoice.additional_charges == null ? "" : String(invoice.additional_charges),
    freight: invoice.freight == null ? "" : String(invoice.freight),
    taxRate: invoice.tax_rate == null ? "" : String(invoice.tax_rate),
    taxRateType: invoice.tax_rate_type || "",
    lineItems: invoice.line_items || [],
  };
}

export function normalizeApiRecord(invoice, options = {}) {
  const values = mapInvoiceFields(invoice);
  const sourceFilename = invoice.source_filename || "";
  const validationIssues = invoice.validation_issues || [];
  const isValid = invoice.validation_status === "valid";
  const isSubmitted = invoice.submission_status === "submitted";

  return {
    id: invoice.id,
    localKey: options.localKey || `db-${invoice.id}`,
    sourceFilename,
    documentAvailable: Boolean(invoice.document_available),
    documentContentType: invoice.document_content_type || null,
    documentSizeBytes: invoice.document_size_bytes ?? null,
    fileName: sourceFilename || `Invoice ${invoice.invoice_number || invoice.id}`,
    fileType: getInvoiceFileType(sourceFilename),
    uploadedAt: invoice.created_at,
    updatedAt: invoice.updated_at,
    previewUrl: options.previewUrl || null,
    invoiceResponse: options.invoiceResponse || {
      validation: { is_valid: isValid, issues: validationIssues },
    },
    editedInvoice: values,
    persistedInvoiceSnapshot: { ...values },
    savedInvoice: isValid ? { ...values } : null,
    validationStatus: invoice.validation_status,
    validationIssues,
    financialIntegrity: invoice.financial_integrity || options.invoiceResponse?.validation?.financial_integrity || null,
    archivedAt: invoice.archived_at || null,
    submissionStatus: invoice.submission_status,
    submissionId: invoice.submission_id,
    submissionInProgress: Boolean(invoice.submission_in_progress),
    submissionResult: isSubmitted ? {
      submission_id: invoice.submission_id,
      status: "submitted",
      message: invoice.submission_message || "Submission recorded.",
      invoice_number: invoice.invoice_number,
    } : null,
    duplicateStatus: invoice.duplicate_status || "no_duplicate",
    duplicateMatches: invoice.duplicate_matches || [],
    duplicateOfInvoiceId: invoice.duplicate_of_invoice_id || null,
    duplicateReviewDecision: invoice.duplicate_review_decision || null,
    duplicateReviewedCandidateIds: invoice.duplicate_reviewed_candidate_ids || [],
    duplicateReviewReason: invoice.duplicate_review_reason || "",
    submissionError: "",
    documentReviewAccepted: Boolean(options.documentReviewAccepted),
    saveError: "",
    saveMessage: "",
    isDirty: false,
  };
}

export function toInvoiceRecordPayload(values, sourceFilename) {
  const optionalAmount = (value) => String(value ?? "").trim() === "" ? null : Number(value);
  return {
    source_filename: sourceFilename || null,
    invoice_number: values.invoiceNumber.trim() || null,
    invoice_date: values.invoiceDate || null,
    vendor_name: values.vendorName.trim() || null,
    vendor_gstin: values.vendorGstin.trim() || null,
    customer_name: values.customerName.trim() || null,
    subtotal: optionalAmount(values.subtotal),
    taxable_amount: optionalAmount(values.taxableAmount),
    cgst: optionalAmount(values.cgst),
    sgst: optionalAmount(values.sgst),
    igst: optionalAmount(values.igst),
    total_amount: optionalAmount(values.totalAmount),
    discount: optionalAmount(values.discount),
    additional_charges: optionalAmount(values.additionalCharges),
    freight: optionalAmount(values.freight),
    tax_rate: optionalAmount(values.taxRate),
    tax_rate_type: values.taxRateType || null,
    line_items: values.lineItems || [],
  };
}

export function toInvoiceDocumentFormData(invoicePayload, file) {
  const formData = new FormData();
  formData.append("invoice_json", JSON.stringify(invoicePayload));
  formData.append("file", file);
  return formData;
}

export function toFinancePayload(values) {
  const optionalAmount = (value) => String(value ?? "").trim() === "" ? null : Number(value);
  return {
    invoice_number: values.invoiceNumber.trim(),
    invoice_date: values.invoiceDate,
    vendor_name: values.vendorName.trim(),
    vendor_gstin: values.vendorGstin.trim() || null,
    customer_name: values.customerName.trim(),
    subtotal: optionalAmount(values.subtotal),
    cgst: optionalAmount(values.cgst),
    sgst: optionalAmount(values.sgst),
    igst: String(values.igst).trim() === "" ? null : Number(values.igst),
    total_amount: Number(values.totalAmount),
    taxable_amount: optionalAmount(values.taxableAmount),
    discount: optionalAmount(values.discount),
    additional_charges: optionalAmount(values.additionalCharges),
    freight: optionalAmount(values.freight),
    tax_rate: optionalAmount(values.taxRate),
    tax_rate_type: values.taxRateType || null,
    line_items: values.lineItems || [],
  };
}

export function getApiErrorMessage(error) {
  if (error.code === "ECONNABORTED" || error.code === "ETIMEDOUT") {
    return "Processing took too long. Try a smaller document or check that the OCR and extraction services are running.";
  }
  if (error.code === "ERR_NETWORK") {
    return `Could not reach the invoice processing server at ${API_BASE_URL}. Check that the backend is running and try again.`;
  }
  const detail = error.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((issue) => issue.msg).filter(Boolean).join(" ");
  if (detail?.issues) return `${detail.message || "Request failed"}: ${detail.issues.join("; ")}`;
  if (detail?.message) return detail.message;
  return error.message || "The request failed. Please try again.";
}

export const invoiceApi = api;
