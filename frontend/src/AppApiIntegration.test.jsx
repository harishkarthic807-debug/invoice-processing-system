import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

let apiInstance;
let originalAdapter;

afterEach(() => {
  cleanup();
  if (apiInstance) apiInstance.defaults.adapter = originalAdapter;
  apiInstance = undefined;
  originalAdapter = undefined;
  vi.unstubAllEnvs();
});

it("routes rendered API requests and document downloads through the configured backend", async () => {
  vi.stubEnv("VITE_API_BASE_URL", "https://api.example.test/api/");
  vi.stubEnv("PROD", true);

  const [{ default: App }, { API_BASE_URL, invoiceApi }] = await Promise.all([
    import("./App.jsx"),
    import("./invoiceApi.js"),
  ]);
  apiInstance = invoiceApi;
  originalAdapter = invoiceApi.defaults.adapter;

  const requests = [];
  const demoInvoice = {
    id: 42,
    invoice_number: "INV-DEMO-001",
    source_filename: "invoice.pdf",
    document_available: true,
    validation_status: "valid",
    validation_issues: [],
    submission_status: "not_submitted",
    duplicate_status: "no_duplicate",
    created_at: "2026-11-27T10:00:00Z",
    updated_at: "2026-11-27T10:00:00Z",
  };
  invoiceApi.defaults.adapter = async (config) => {
    requests.push({
      path: config.url,
      baseURL: config.baseURL,
      fullUrl: invoiceApi.getUri(config),
    });

    return {
      data: config.url === "/api/invoices/stats"
        ? { total_invoices: 0, pending_review: 0, validated: 0, submitted: 0, duplicate_alerts: 0 }
        : config.url === "/api/invoices"
          ? { items: [demoInvoice], total: 1, limit: 5, offset: 0 }
          : [],
      status: 200,
      statusText: "OK",
      headers: {},
      config,
    };
  };

  render(<App />);
  await waitFor(() => expect(requests).toHaveLength(2));

  expect(API_BASE_URL).toBe("https://api.example.test");
  expect(invoiceApi.defaults.baseURL).toBe(API_BASE_URL);
  expect(requests).toEqual(expect.arrayContaining([
    expect.objectContaining({
      path: "/api/invoices/stats",
      baseURL: API_BASE_URL,
      fullUrl: "https://api.example.test/api/invoices/stats",
    }),
    expect.objectContaining({
      path: "/api/invoices",
      baseURL: API_BASE_URL,
      fullUrl: "https://api.example.test/api/invoices?limit=5&offset=0",
    }),
  ]));

  fireEvent.click(await screen.findByRole("button", { name: "Review INV-DEMO-001" }));

  const downloadLink = await screen.findByRole("link", { name: "Open original document" });
  expect(downloadLink.getAttribute("href")).toBe(
    "https://api.example.test/api/invoices/42/document",
  );
});
