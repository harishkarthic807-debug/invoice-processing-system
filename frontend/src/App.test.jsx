import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import App from "./App";

const { mockApi } = vi.hoisted(() => ({
  mockApi: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));

vi.mock("./invoiceApi", async (importOriginal) => ({
  ...(await importOriginal()),
  invoiceApi: mockApi,
}));

const extractedInvoice = {
  invoice_number: "INV-UI-001",
  invoice_date: "2026-11-26",
  vendor_name: "Northwind Supplies",
  vendor_gstin: "33ABCDE1234F1Z5",
  customer_name: "Contoso India",
  subtotal: 1000,
  cgst: 90,
  sgst: 90,
  igst: null,
  total_amount: 1180,
};

function uploadResponse() {
  return {
    data: {
      message: "Invoice processed successfully",
      filename: "invoice.pdf",
      extracted_text: [{ text: "Invoice OCR", confidence: 0.99 }],
      structured_invoice: extractedInvoice,
      validation: {
        is_valid: true,
        issues: [],
        financial_integrity: {
          status: "WARNING", passed: 1, warnings: 1, failed: 1, tolerance: 1,
          checks: [
            { check_name: "Matching total", status: "PASS", explanation: "Amounts match." },
            { check_name: "Taxable basis", status: "WARNING", explanation: "Confirm the discount basis." },
            { check_name: "Invoice total", status: "FAIL", explanation: "Actual amount differs." },
            { check_name: "Tax rate", status: "NOT_CHECKED", explanation: "Rate meaning is missing." },
          ],
        },
      },
      duplicate_check: { classification: "no_duplicate", matches: [], message: "No match" },
      document_analysis: {
        page_count: 2,
        pages: [
          { page_number: 1, document_type: "tax_invoice", copy_type: "original", copy_group_id: "invoice-1-original", ocr_confidence: 0.93 },
          { page_number: 2, document_type: "eway_bill", copy_type: "unspecified", copy_group_id: null, ocr_confidence: 0.81 },
        ],
        invoice_groups: [{ invoice_group_id: "invoice-1", invoice_number: "INV-UI-001", page_numbers: [1], copy_group_ids: ["invoice-1-original"] }],
        copy_groups: [{ copy_group_id: "invoice-1-original", invoice_group_id: "invoice-1", copy_type: "original", page_numbers: [1], quality_score: 0.93 }],
        supporting_documents: [{ page_number: 2, document_type: "eway_bill", invoice_group_id: "invoice-1", eway_bill_number: "181000123456", vehicle_number: "TN09AB1234" }],
        conflicts: [{ field: "total_amount", values: [{ value: 1180, page_numbers: [1] }, { value: 1280, page_numbers: [3] }] }],
        warnings: ["Conflicting total amount values were found across invoice pages."],
        multiple_invoices_detected: false,
        review_required: true,
        primary_copy_group_id: "invoice-1-original",
        extraction_page_numbers: [1],
        field_sources: { invoice_number: { page_number: 1, confidence: 0.93, low_confidence: false } },
      },
    },
  };
}

async function openWorkspace() {
  render(<App />);
  const navigation = await screen.findByRole("navigation", { name: "Primary navigation" });
  fireEvent.click(within(navigation).getByRole("button", { name: "Workspace" }));
}

function selectFile(file) {
  fireEvent.change(screen.getByLabelText("Choose invoice document"), {
    target: { files: [file] },
  });
}

describe("invoice upload workflow", () => {
  beforeEach(() => {
    mockApi.get.mockImplementation((url) => Promise.resolve({
      data: url.endsWith("/stats")
        ? { total_invoices: 0, pending_review: 0, validated: 0, submitted: 0, duplicate_alerts: 0 }
        : url.endsWith("/audit")
          ? []
          : { items: [], total: 0, limit: 5, offset: 0 },
    }));
    mockApi.post.mockReset();
    mockApi.delete.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.restoreAllMocks();
  });

  it("opens the dashboard directly without restoring a session", async () => {
    render(<App />);
    expect(await screen.findByRole("navigation", { name: "Primary navigation" })).toBeTruthy();
    await waitFor(() => expect(mockApi.get).toHaveBeenCalled());
    expect(mockApi.get.mock.calls.some(([url]) => url.includes("/api/auth/"))).toBe(false);
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });

  it("shows PDF file information before processing", async () => {
    await openWorkspace();
    selectFile(new File(["pdf"], "invoice.pdf", { type: "application/pdf" }));

    expect(screen.getByText("invoice.pdf")).toBeTruthy();
    expect(screen.getByText("PDF · 1 KB · Page count after processing")).toBeTruthy();
    expect(screen.getByLabelText("PDF file information")).toBeTruthy();
  });

  it("rejects unsupported files with a useful message", async () => {
    await openWorkspace();
    selectFile(new File(["text"], "notes.txt", { type: "text/plain" }));

    expect(screen.getByRole("alert").textContent).toContain("Choose a PDF, PNG, JPG, or JPEG invoice");
  });

  it("keeps loading during upload, prevents a duplicate request, and opens invoice review", async () => {
    await openWorkspace();
    selectFile(new File(["pdf"], "invoice.pdf", { type: "application/pdf" }));

    let finishUpload;
    mockApi.post.mockReturnValue(new Promise((resolve) => { finishUpload = resolve; }));
    const button = screen.getByRole("button", { name: /Upload and process/ });
    fireEvent.click(button);
    fireEvent.click(button);

    expect(screen.getByRole("status").textContent).toContain("Processing your invoice");
    expect(button.disabled).toBe(true);
    expect(mockApi.post).toHaveBeenCalledTimes(1);

    finishUpload(uploadResponse());
    expect(await screen.findByRole("heading", { name: "Invoice details" })).toBeTruthy();
    expect(screen.getByLabelText(/Invoice number/).value).toBe("INV-UI-001");
    const integrity = screen.getByRole("region", { name: "Financial Integrity Checks" });
    expect(integrity.querySelector(".integrity-status").className).toContain("integrity-warning");
    expect(integrity.querySelector(".integrity-check.integrity-pass")).toBeTruthy();
    expect(integrity.querySelector(".integrity-check.integrity-warning")).toBeTruthy();
    expect(integrity.querySelector(".integrity-check.integrity-fail")).toBeTruthy();
    expect(integrity.querySelector(".integrity-check.integrity-not_checked")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Document analysis" })).toBeTruthy();
    expect(screen.getByText(/Page 2: E-way bill/)).toBeTruthy();
    expect(screen.getByText(/total amount: 1180 \(page 1\); 1280 \(page 3\)/i)).toBeTruthy();
    expect(screen.getByText("Save this invoice to record your review acknowledgment.")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  });

  it("saves the original document with the reviewed invoice", async () => {
    await openWorkspace();
    const file = new File(["sample-pdf"], "invoice.pdf", { type: "application/pdf" });
    selectFile(file);
    mockApi.post.mockImplementation((url) => {
      if (url.endsWith("/api/invoice/upload")) return Promise.resolve(uploadResponse());
      return Promise.resolve({ data: {
        ...extractedInvoice,
        id: 93,
        source_filename: "invoice.pdf",
        document_available: true,
        document_content_type: "application/pdf",
        document_size_bytes: file.size,
        validation_status: "valid",
        validation_issues: [],
        submission_status: "not_submitted",
        duplicate_status: "no_duplicate",
        duplicate_matches: [],
        created_at: "2026-11-27T10:00:00Z",
        updated_at: "2026-11-27T10:00:00Z",
      } });
    });

    fireEvent.click(screen.getByRole("button", { name: /Upload and process/ }));
    await screen.findByRole("heading", { name: "Invoice details" });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText("Invoice saved to history and validated.")).toBeTruthy();
    const [url, formData, config] = mockApi.post.mock.calls.find(([requestUrl]) => (
      requestUrl.endsWith("/api/invoices/with-document")
    ));
    expect(url).toBe("/api/invoices/with-document");
    expect(formData.get("file")).toBe(file);
    expect(JSON.parse(formData.get("invoice_json")).source_filename).toBe("invoice.pdf");
    expect(config.headers["Idempotency-Key"]).toMatch(/^draft-/);
  });

  it("ends loading and displays the backend error when processing fails", async () => {
    await openWorkspace();
    selectFile(new File(["pdf"], "invoice.pdf", { type: "application/pdf" }));
    mockApi.post.mockRejectedValue({ response: { data: { detail: "OCR could not read PDF page 2." } } });

    fireEvent.click(screen.getByRole("button", { name: /Upload and process/ }));

    expect((await screen.findByRole("alert")).textContent).toContain("OCR could not read PDF page 2");
    expect(screen.getByRole("button", { name: /Upload and process/ }).disabled).toBe(false);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("opens the review, duplicate, and audit views", async () => {
    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "Primary navigation" });
    const tabs = within(navigation).getAllByRole("button");
    expect(tabs.map((tab) => tab.textContent.trim())).toEqual([
      "Workspace", "Review Studio", "Invoice History", "Duplicate Intelligence", "Audit Trail",
    ]);
    expect(screen.getByRole("heading", { name: "Workspace" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Overview" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Document Intake" })).toBeNull();
    const metrics = screen.getByRole("region", { name: "Invoice metrics" });
    const uploadHeading = screen.getByRole("heading", { name: "Invoice document" });
    const recentHeading = screen.getByRole("heading", { name: "Recent Invoices" });
    expect(within(metrics).getByText("Invoices processed")).toBeTruthy();
    expect(metrics.compareDocumentPosition(uploadHeading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(uploadHeading.compareDocumentPosition(recentHeading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByText("Every page has a purpose.")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Identity review queue" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Invoice activity" })).toBeNull();

    fireEvent.click(within(navigation).getByRole("button", { name: "Review Studio" }));
    expect(await screen.findByRole("heading", { name: "No invoice selected" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Invoice metrics" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Recent Invoices" })).toBeNull();

    fireEvent.click(within(navigation).getByRole("button", { name: "Duplicate Intelligence" }));
    expect(await screen.findByRole("heading", { name: "No duplicate matches" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Invoice document" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Invoice activity" })).toBeNull();

    fireEvent.click(within(navigation).getByRole("button", { name: "Audit Trail" }));
    expect(await screen.findByRole("heading", { name: "No audit events yet" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Recent Invoices" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Identity review queue" })).toBeNull();
    expect(mockApi.get).toHaveBeenCalledTimes(5);
  });

  it("loads recent invoices, shows current statistics, and opens the selected invoice for review", async () => {
    const savedRecord = {
      ...extractedInvoice,
      invoice_number: "INV-UI-RECENT",
      id: 82,
      source_filename: "recent-invoice.pdf",
      validation_status: "valid",
      validation_issues: [],
      submission_status: "not_submitted",
      submission_id: null,
      submission_in_progress: false,
      duplicate_status: "no_duplicate",
      duplicate_matches: [],
      duplicate_of_invoice_id: null,
      duplicate_review_decision: null,
      duplicate_reviewed_candidate_ids: [],
      created_at: "2026-11-27T10:00:00Z",
      updated_at: "2026-11-27T10:00:00Z",
      archived_at: null,
    };
    mockApi.get.mockImplementation((url) => Promise.resolve({
      data: url.endsWith("/stats")
        ? { total_invoices: 12, pending_review: 3, validated: 9, submitted: 4, duplicate_alerts: 2 }
        : url.endsWith("/audit")
          ? []
          : { items: [savedRecord], total: 1, limit: 5, offset: 0 },
    }));

    render(<App />);

    expect(await screen.findByRole("row", { name: /INV-UI-RECENT/ })).toBeTruthy();
    expect(within(screen.getByText("Invoices processed").parentElement).getByText("12")).toBeTruthy();
    expect(within(screen.getByText("Pending review").parentElement).getByText("3")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Review INV-UI-RECENT" }));

    expect(await screen.findByRole("heading", { name: "Invoice details" })).toBeTruthy();
    expect(screen.getByLabelText(/Invoice number/).value).toBe("INV-UI-RECENT");
    expect(mockApi.get.mock.calls.filter(([url]) => url.endsWith("/api/invoices/stats"))).toHaveLength(1);
    expect(mockApi.get.mock.calls.filter(([url]) => url.endsWith("/api/invoices"))).toHaveLength(1);
  });

  it("requires saved invoices with document warnings to be acknowledged before finance submission", async () => {
    await openWorkspace();
    selectFile(new File(["pdf"], "invoice.pdf", { type: "application/pdf" }));
    mockApi.post.mockImplementation((url) => {
      if (url.endsWith("/api/invoice/upload")) return Promise.resolve(uploadResponse());
      if (url.endsWith("/document-review")) return Promise.resolve({ data: { message: "Document review recorded." } });
      return Promise.resolve({ data: {
        ...extractedInvoice,
        id: 41,
        source_filename: "invoice.pdf",
        validation_status: "valid",
        validation_issues: [],
        submission_status: "not_submitted",
        submission_id: null,
        submission_in_progress: false,
        duplicate_status: "no_duplicate",
        duplicate_matches: [],
        duplicate_of_invoice_id: null,
        duplicate_reviewed_candidate_ids: [],
        created_at: "2026-11-27T10:00:00Z",
        updated_at: "2026-11-27T10:00:00Z",
      } });
    });

    fireEvent.click(screen.getByRole("button", { name: /Upload and process/ }));
    await screen.findByRole("heading", { name: "Invoice details" });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Invoice saved to history and validated.")).toBeTruthy();

    const submitButton = screen.getByRole("button", { name: /Submit to finance/ });
    expect(submitButton.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "I reviewed the pages and warnings" }));

    expect(await screen.findByRole("button", { name: "Document review acknowledged" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Archive invoice" })).toBeTruthy();
    await waitFor(() => expect(submitButton.disabled).toBe(false));
  });

  it("asks before archiving an invoice and removes it from history", async () => {
    const savedRecord = {
      ...extractedInvoice,
      id: 41,
      source_filename: "invoice.pdf",
      validation_status: "valid",
      validation_issues: [],
      submission_status: "not_submitted",
      submission_id: null,
      submission_in_progress: false,
      duplicate_status: "no_duplicate",
      duplicate_matches: [],
      duplicate_of_invoice_id: null,
      duplicate_reviewed_candidate_ids: [],
      created_at: "2026-11-27T10:00:00Z",
      updated_at: "2026-11-27T10:00:00Z",
      archived_at: null,
    };
    let archived = false;
    mockApi.get.mockImplementation((url, config) => Promise.resolve({
      data: url.endsWith("/stats")
        ? { total_invoices: archived ? 0 : 1, pending_review: 0, validated: archived ? 0 : 1, submitted: 0, duplicate_alerts: 0 }
        : url.endsWith("/audit")
          ? []
          : config?.params?.include_archived
            ? { items: archived ? [{ ...savedRecord, archived_at: "2026-11-27T10:10:00Z" }] : [savedRecord], total: 1, limit: 100, offset: 0 }
            : { items: archived ? [] : [savedRecord], total: archived ? 0 : 1, limit: 10, offset: 0 },
    }));
    mockApi.delete.mockImplementation(() => {
      archived = true;
      return Promise.resolve({ status: 204 });
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);

    render(<App />);
    const navigation = await screen.findByRole("navigation", { name: "Primary navigation" });
    fireEvent.click(within(navigation).getByRole("button", { name: "Invoice History" }));
    expect(await screen.findByRole("row", { name: /INV-UI-001/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Archive INV-UI-001" }));

    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining("audit history will be kept"));
    expect(mockApi.delete).toHaveBeenCalledWith(expect.stringMatching(/\/api\/invoices\/41$/));
    expect(await screen.findByRole("status")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("row", { name: /INV-UI-001/ })).toBeNull());
    expect(screen.getByText(/INV-UI-001 was archived/)).toBeTruthy();
  });

  it("keeps the invoice when archive confirmation is cancelled", async () => {
    const savedRecord = {
      ...extractedInvoice,
      id: 41,
      source_filename: "invoice.pdf",
      validation_status: "valid",
      validation_issues: [],
      submission_status: "not_submitted",
      submission_in_progress: false,
      duplicate_status: "no_duplicate",
      duplicate_matches: [],
    };
    mockApi.get.mockImplementation((url) => Promise.resolve({
      data: url.endsWith("/stats")
        ? { total_invoices: 1, pending_review: 0, validated: 1, submitted: 0, duplicate_alerts: 0 }
        : url.endsWith("/audit")
          ? []
          : { items: [savedRecord], total: 1, limit: 10, offset: 0 },
    }));
    vi.spyOn(window, "confirm").mockReturnValue(false);

    render(<App />);
    fireEvent.click(within(await screen.findByRole("navigation", { name: "Primary navigation" })).getByRole("button", { name: "Invoice History" }));
    expect(await screen.findByRole("row", { name: /INV-UI-001/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Archive INV-UI-001" }));

    expect(window.confirm).toHaveBeenCalled();
    expect(mockApi.delete).not.toHaveBeenCalled();
    expect(screen.getByRole("row", { name: /INV-UI-001/ })).toBeTruthy();
  });

  it("shows an archive error and keeps the invoice visible", async () => {
    const savedRecord = {
      ...extractedInvoice,
      id: 41,
      source_filename: "invoice.pdf",
      validation_status: "valid",
      validation_issues: [],
      submission_status: "not_submitted",
      submission_in_progress: false,
      duplicate_status: "no_duplicate",
      duplicate_matches: [],
    };
    mockApi.get.mockImplementation((url) => Promise.resolve({
      data: url.endsWith("/stats")
        ? { total_invoices: 1, pending_review: 0, validated: 1, submitted: 0, duplicate_alerts: 0 }
        : url.endsWith("/audit")
          ? []
          : { items: [savedRecord], total: 1, limit: 10, offset: 0 },
    }));
    mockApi.delete.mockRejectedValue({ response: { data: { detail: "Database is locked." } } });
    vi.spyOn(window, "confirm").mockReturnValue(true);

    render(<App />);
    fireEvent.click(within(await screen.findByRole("navigation", { name: "Primary navigation" })).getByRole("button", { name: "Invoice History" }));
    expect(await screen.findByRole("row", { name: /INV-UI-001/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Archive INV-UI-001" }));

    expect((await screen.findByRole("alert")).textContent).toContain("Could not archive INV-UI-001: Database is locked.");
    expect(screen.getByRole("row", { name: /INV-UI-001/ })).toBeTruthy();
  });

  it("keeps archived invoices available in the audit selector", async () => {
    const archivedRecord = {
      ...extractedInvoice,
      id: 52,
      source_filename: "archived.pdf",
      validation_status: "valid",
      validation_issues: [],
      submission_status: "not_submitted",
      duplicate_status: "no_duplicate",
      duplicate_matches: [],
      created_at: "2026-11-20T10:00:00Z",
      updated_at: "2026-11-27T10:00:00Z",
      archived_at: "2026-11-27T10:00:00Z",
    };
    mockApi.get.mockImplementation((url, config) => Promise.resolve({
      data: url.endsWith("/stats")
        ? { total_invoices: 0, pending_review: 0, validated: 0, submitted: 0, duplicate_alerts: 0 }
        : url.endsWith("/audit")
          ? []
          : config?.params?.include_archived
            ? { items: [archivedRecord], total: 1, limit: 100, offset: 0 }
            : { items: [], total: 0, limit: 5, offset: 0 },
    }));

    render(<App />);
    fireEvent.click(within(await screen.findByRole("navigation", { name: "Primary navigation" })).getByRole("button", { name: "Audit Trail" }));

    const selector = await screen.findByLabelText("Select invoice");
    await waitFor(() => expect(within(selector).getByRole("option", { name: /INV-UI-001.*Archived/ })).toBeTruthy());
    expect(mockApi.get.mock.calls.some(([, config]) => config?.params?.include_archived)).toBe(true);
  });
});
