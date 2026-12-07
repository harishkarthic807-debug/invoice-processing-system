import { afterEach, describe, expect, it, vi } from "vitest";
import {
  API_BASE_URL,
  invoiceApi,
  resolveApiBaseUrl,
} from "./invoiceApi";

const originalAdapter = invoiceApi.defaults.adapter;

afterEach(() => {
  invoiceApi.defaults.adapter = originalAdapter;
  vi.restoreAllMocks();
});

describe("API configuration", () => {
  it("uses the current origin for proxied development requests", () => {
    const localOrigin = "http://127.0.0.1:5173";
    expect(resolveApiBaseUrl("", false, localOrigin)).toBe(localOrigin);
    expect(resolveApiBaseUrl("https://api.example.test", false, localOrigin)).toBe(localOrigin);
    expect(invoiceApi.defaults.baseURL).toBe(API_BASE_URL);
  });

  it("requires a configured API origin in production", () => {
    expect(resolveApiBaseUrl(" https://api.example.test ", true)).toBe("https://api.example.test");
    expect(resolveApiBaseUrl("https://api.example.test/api/", true)).toBe("https://api.example.test");
    expect(() => resolveApiBaseUrl("", true, "https://frontend.vercel.app")).toThrow(
      "VITE_API_BASE_URL must be set",
    );
  });

  it("constructs API endpoints once under the configured backend origin", () => {
    const productionBaseUrl = resolveApiBaseUrl("https://api.example.test/api/", true);
    expect(invoiceApi.getUri({
      baseURL: productionBaseUrl,
      url: "/api/invoices",
    })).toBe("https://api.example.test/api/invoices");
    expect(invoiceApi.getUri({ url: "/api/invoices" })).toBe(`${API_BASE_URL}/api/invoices`);
  });

  it("passes API errors through for normal UI handling", async () => {
    invoiceApi.defaults.adapter = (config) => Promise.reject({
      config,
      response: { status: 401, config, data: { detail: "Invoice not found." } },
      isAxiosError: true,
    });

    await expect(invoiceApi.get("/api/invoices")).rejects.toMatchObject({
      response: { status: 401, data: { detail: "Invoice not found." } },
    });
  });

  it("does not attach session credentials or CSRF tokens to API requests", async () => {
    let requestConfig;
    invoiceApi.defaults.adapter = async (config) => {
      requestConfig = config;
      return { data: {}, status: 200, statusText: "OK", headers: {}, config };
    };

    await invoiceApi.post("/api/invoices", {});

    expect(requestConfig.withCredentials).toBeUndefined();
    expect(requestConfig.headers.has("X-CSRF-Token")).toBe(false);
  });
});
