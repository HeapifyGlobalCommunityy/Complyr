/**
 * Complyr one-API-key JS/TS SDK (zero runtime dependencies; uses native fetch).
 * Exposes all 8 core capabilities: watch, check, explain, map, remediate,
 * evidence, kyc, and vendor.
 */

export interface ComplyrClientOptions {
  baseUrl: string;
  apiKey: string;
  fetchImpl?: typeof fetch;
}

export class ComplyrAPIError extends Error {
  readonly statusCode: number;
  readonly payload: unknown;

  constructor(statusCode: number, message: string, payload?: unknown) {
    super(`Complyr API error ${statusCode}: ${message}`);
    this.name = "ComplyrAPIError";
    this.statusCode = statusCode;
    this.payload = payload;
  }
}

export class ComplyrClient {
  private readonly baseUrl: string;
  private readonly apiKey: string;
  private readonly fetchImpl: typeof fetch;

  constructor(options: ComplyrClientOptions) {
    if (!options.baseUrl?.trim()) {
      throw new Error("baseUrl must be a non-empty URL");
    }
    if (!options.apiKey?.trim()) {
      throw new Error("apiKey must be a non-empty string");
    }
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.apiKey = options.apiKey.trim();
    this.fetchImpl = options.fetchImpl ?? globalThis.fetch;
  }

  private async request<T = unknown>(
    method: string,
    path: string,
    body?: unknown
  ): Promise<T> {
    const res = await this.fetchImpl(`${this.baseUrl}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${this.apiKey}`,
        Accept: "application/json",
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });

    let payload: unknown;
    const text = await res.text();
    try {
      payload = text ? JSON.parse(text) : null;
    } catch {
      payload = text;
    }

    if (!res.ok) {
      let msg = String(payload);
      if (payload && typeof payload === "object") {
        const rec = payload as Record<string, unknown>;
        const err = rec.error as Record<string, unknown> | undefined;
        msg = String(err?.message ?? rec.detail ?? msg);
      }
      throw new ComplyrAPIError(res.status, msg, payload);
    }
    return payload as T;
  }

  // --- 8 unified methods ---

  watch<T = unknown>(): Promise<T> {
    return this.request<T>("POST", "/crawl");
  }

  sources<T = unknown>(): Promise<T> {
    return this.request<T>("GET", "/v1/regulations/sources");
  }

  check<T = unknown>(payload: Record<string, unknown>): Promise<T> {
    return this.request<T>("POST", "/v1/compliance/check", payload);
  }

  explain<T = unknown>(payload: Record<string, unknown>): Promise<T> {
    return this.request<T>("POST", "/v1/prag/reason", payload);
  }

  map<T = unknown>(obligationId: string): Promise<T> {
    return this.request<T>(
      "GET",
      `/v1/graph/obligations/${encodeURIComponent(obligationId)}/chain`
    );
  }

  remediate<T = unknown>(payload: Record<string, unknown>): Promise<T> {
    return this.request<T>("POST", "/v1/compliance/remediate", payload);
  }

  approveRemediation<T = unknown>(
    planId: string,
    payload: Record<string, unknown>
  ): Promise<T> {
    return this.request<T>(
      "POST",
      `/v1/compliance/remediate/${encodeURIComponent(planId)}/approve`,
      payload
    );
  }

  evidence<T = unknown>(payload: Record<string, unknown>): Promise<T> {
    return this.request<T>("POST", "/v1/exports", payload);
  }

  verifyEvidence<T = unknown>(exportId: string): Promise<T> {
    return this.request<T>(
      "GET",
      `/v1/exports/${encodeURIComponent(exportId)}/verify`
    );
  }

  kyc() {
    return {
      checkVcip: <T = unknown>(payload: Record<string, unknown>) =>
        this.request<T>("POST", "/v1/kyc/vcip/check", payload),
      periodicReview: <T = unknown>(payload: Record<string, unknown>) =>
        this.request<T>("POST", "/v1/kyc/periodic-review", payload),
      amlScenarios: <T = unknown>() =>
        this.request<T>("GET", "/v1/kyc/aml/scenarios"),
      screenSanctions: <T = unknown>(payload: Record<string, unknown>) =>
        this.request<T>("POST", "/v1/kyc/sanctions/screen", payload),
      checkDrift: <T = unknown>(payload: Record<string, unknown>) =>
        this.request<T>("POST", "/v1/kyc/drift/check", payload),
      createCaseFile: <T = unknown>(payload: Record<string, unknown>) =>
        this.request<T>("POST", "/v1/kyc/case-files", payload),
    };
  }

  vendor() {
    return {
      list: <T = unknown>() => this.request<T>("GET", "/v1/vendors"),
      alerts: <T = unknown>() => this.request<T>("GET", "/v1/vendors/alerts"),
      risk: <T = unknown>(vendorId: string) =>
        this.request<T>("GET", `/v1/vendors/${encodeURIComponent(vendorId)}/risk`),
    };
  }
}
