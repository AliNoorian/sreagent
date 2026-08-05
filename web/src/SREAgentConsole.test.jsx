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
});
