import axios from "axios";

export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

export function mapInvoiceFields(invoice) {
  return {
    invoiceNumber: invoice.invoice_number ?? "",
    invoiceDate: invoice.invoice_date ?? "",
    vendorName: invoice.vendor_name ?? "",
    vendorGstin: invoice.vendor_gstin ?? "",
    customerName: invoice.customer_name ?? "",
    subtotal: invoice.subtotal == null ? "" : String(invoice.subtotal),
    cgst: invoice.cgst == null ? "" : String(invoice.cgst),
    sgst: invoice.sgst == null ? "" : String(invoice.sgst),
    igst: invoice.igst == null ? "" : String(invoice.igst),
    totalAmount: invoice.total_amount == null ? "" : String(invoice.total_amount),
  };
}

export function normalizeApiRecord(invoice, options = {}) {
  const values = mapInvoiceFields(invoice);
  const validationIssues = invoice.validation_issues || [];
  const isValid = invoice.validation_status === "valid";
  const isSubmitted = invoice.submission_status === "submitted";

  return {
    id: invoice.id,
    localKey: options.localKey || `db-${invoice.id}`,
    sourceFilename: invoice.source_filename || "",
    fileName: invoice.source_filename || `Invoice ${invoice.invoice_number || invoice.id}`,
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
    cgst: optionalAmount(values.cgst),
    sgst: optionalAmount(values.sgst),
    igst: optionalAmount(values.igst),
    total_amount: optionalAmount(values.totalAmount),
  };
}

export function toFinancePayload(values) {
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

export function getApiErrorMessage(error) {
  const detail = error.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((issue) => issue.msg).filter(Boolean).join(" ");
  if (detail?.issues) return `${detail.message || "Request failed"}: ${detail.issues.join("; ")}`;
  if (detail?.message) return detail.message;
  return error.message || "The request failed. Please try again.";
}

export const invoiceApi = axios;
