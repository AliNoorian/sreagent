// @vitest-environment happy-dom

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SREAgentConsole from "./SREAgentConsole.jsx";

const jsonResponse = (body, status = 200) => Promise.resolve({
  ok: status >= 200 && status < 300,
  status,
  json: () => Promise.resolve(body),
});

const sseResponse = (body) => {
  const encoded = new TextEncoder().encode(body);
  let delivered = false;
  return Promise.resolve({
    ok: true,
    status: 200,
    body: {
      getReader: () => ({
        read: async () => {
          if (delivered) return { done: true, value: undefined };
          delivered = true;
          return { done: false, value: encoded };
        },
      }),
    },
  });
};

describe("SREAgent dashboard shell", () => {
  let container;
  let root;

  beforeEach(() => {
    globalThis.IS_REACT_ACT_ENVIRONMENT = true;
    window.localStorage.clear();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    vi.stubGlobal("fetch", vi.fn((url) => {
      if (String(url).endsWith("/api/v1/auth/bootstrap")) {
        return jsonResponse({ required: false });
      }
      if (String(url).endsWith("/api/v1/auth/me")) {
        return jsonResponse({
          id: "user-1",
          login: "admin",
          name: "Maya Okafor",
          role: "owner",
          teams: ["platform"],
          org: { slug: "main" },
        });
      }
      if (String(url).endsWith("/api/v1/copilot/status")) {
        return jsonResponse({
          configured: true,
          provider: "openai_compatible",
          model: "qwen/tool-model",
        });
      }
      return jsonResponse({ detail: "Unexpected test request" }, 404);
    }));
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
    delete globalThis.IS_REACT_ACT_ENVIRONMENT;
  });

  const renderConsole = async () => {
    await act(async () => {
      root.render(<SREAgentConsole />);
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  };

  it("renders the authenticated operations workspace with grouped navigation", async () => {
    await renderConsole();

    expect(container.querySelector(".sre-shell")).toBeTruthy();
    expect(container.querySelector(".sre-sidebar")).toBeTruthy();
    expect(container.querySelector(".sre-main")).toBeTruthy();
    expect(container.textContent).toContain("Reliability control plane");
    expect([...container.querySelectorAll(".sre-nav-label")]
      .map((label) => label.textContent)).toEqual(["operate", "manage"]);
    expect(container.textContent).toContain("One Shot");
    expect(container.textContent).toContain("Service Watch");
    expect(container.textContent).toContain("Administration");
    expect(container.querySelector('[aria-current="page"]')?.textContent).toContain("Overview");
  });

  it("keeps Ask SREAgent global, closable, and recoverable", async () => {
    await renderConsole();

    const close = container.querySelector('[aria-label="Close Ask SREAgent"]');
    expect(close).toBeTruthy();
    expect(container.textContent).toContain("AI INVESTIGATION");

    await act(async () => close.click());
    expect(container.querySelector(".sre-ask")).toBeNull();

    const reopen = [...container.querySelectorAll("button")]
      .find((button) => button.textContent.includes("Ask SREAgent"));
    expect(reopen).toBeTruthy();
    await act(async () => reopen.click());
    expect(container.querySelector(".sre-ask")).toBeTruthy();
  });

  it("exposes the mobile navigation drawer without duplicating routes", async () => {
    await renderConsole();

    const open = container.querySelector('[aria-label="Open navigation"]');
    expect(open).toBeTruthy();
    await act(async () => open.click());
    expect(container.querySelector(".sre-sidebar")?.classList.contains("is-open")).toBe(true);
    expect(container.querySelectorAll('.sre-nav-item[aria-current="page"]')).toHaveLength(1);

    const backdrop = container.querySelector('[aria-label="Close navigation"]');
    await act(async () => backdrop.click());
    expect(container.querySelector(".sre-sidebar")?.classList.contains("is-open")).toBe(false);
  });

  it("sends an authenticated investigation and renders the LLM answer", async () => {
    const original = globalThis.fetch.getMockImplementation();
    globalThis.fetch.mockImplementation((url, options = {}) => {
      if (String(url).endsWith("/api/v1/copilot/investigations/stream")) {
        expect(options.method).toBe("POST");
        expect(JSON.parse(options.body)).toMatchObject({
          question: "Why is checkout unhealthy?",
          context: { view: "command" },
        });
        return sseResponse(
          'event: accepted\ndata: {"run_id":"33333333-3333-3333-3333-333333333333"}\n\n'
          + 'event: done\ndata: {"answer":"The LLM found a checkout latency regression.","evidence":[]}\n\n',
        );
      }
      return original(url, options);
    });
    await renderConsole();
    await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));

    expect(container.textContent).toContain("LLM CONNECTED");
    const input = container.querySelector('.sre-ask input[placeholder^="Ask about"]');
    await act(async () => {
      const setValue = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype, "value",
      ).set;
      setValue.call(input, "Why is checkout unhealthy?");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const investigate = [...container.querySelectorAll("button")]
      .find((button) => button.textContent === "Investigate");
    expect(investigate.disabled).toBe(false);
    await act(async () => {
      investigate.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(globalThis.fetch).toHaveBeenCalledWith(
      "/api/v1/copilot/investigations/stream",
      expect.objectContaining({ method: "POST" }),
    );
    expect(container.textContent).toContain("The LLM found a checkout latency regression.");
    expect(container.textContent).toContain("completed");
  });

  it("blocks investigation until an LLM provider is connected", async () => {
    const original = globalThis.fetch.getMockImplementation();
    globalThis.fetch.mockImplementation((url, options = {}) => {
      if (String(url).endsWith("/api/v1/copilot/status")) {
        return jsonResponse({
          configured: false,
          reason: "Ask an administrator to configure and enable a model provider.",
        });
      }
      return original(url, options);
    });
    await renderConsole();
    await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));

    const investigate = [...container.querySelectorAll("button")]
      .find((button) => button.textContent === "Investigate");
    expect(investigate.disabled).toBe(true);
    expect(container.textContent).toContain("LLM NOT CONNECTED");
    expect(container.textContent).toContain("Open LLM settings");
    expect(globalThis.fetch).not.toHaveBeenCalledWith(
      "/api/v1/copilot/investigations/stream",
      expect.anything(),
    );
  });
});
