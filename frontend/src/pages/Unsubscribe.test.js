import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { HelmetProvider } from "react-helmet-async";
import { MemoryRouter } from "react-router-dom";

import Unsubscribe from "./Unsubscribe";
import api from "../lib/api";

jest.mock("../lib/api", () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn() } }));

const TOKEN = "v1.11111111-2222-3333-4444-555555555555.signature";
const byTestId = (id) => document.querySelector(`[data-testid="${id}"]`);

let root;
async function render(url) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root.render(
      <HelmetProvider>
        <MemoryRouter initialEntries={[url]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
          <Unsubscribe />
        </MemoryRouter>
      </HelmetProvider>
    );
  });
}

async function confirm() {
  await act(async () => {
    byTestId("unsubscribe-confirm").click();
  });
}

describe("Unsubscribe page", () => {
  beforeEach(() => {
    api.get.mockReset();
    api.post.mockReset();
  });

  afterEach(() => {
    act(() => root.unmount());
    document.body.innerHTML = "";
  });

  it("checks the link first and does not unsubscribe on page load", async () => {
    api.get.mockResolvedValue({ data: { status: "subscribed" } });
    await render(`/unsubscribe?token=${TOKEN}`);
    expect(api.get).toHaveBeenCalledWith("/newsletter/unsubscribe", { params: { token: TOKEN } });
    expect(api.post).not.toHaveBeenCalled();
    expect(byTestId("unsubscribe-ready")).not.toBeNull();
    expect(byTestId("unsubscribe-confirm").textContent).toContain("Unsubscribe me");
  });

  it("unsubscribes after one click and shows the confirmation", async () => {
    api.get.mockResolvedValue({ data: { status: "subscribed" } });
    api.post.mockResolvedValue({ data: { success: true, status: "unsubscribed" } });
    await render(`/unsubscribe?token=${TOKEN}`);
    await confirm();
    expect(api.post).toHaveBeenCalledWith("/newsletter/unsubscribe", { token: TOKEN });
    expect(byTestId("unsubscribe-done").textContent).toContain("You've been unsubscribed.");
  });

  it("shows a friendly message when already unsubscribed", async () => {
    api.get.mockResolvedValue({ data: { status: "unsubscribed" } });
    await render(`/unsubscribe?token=${TOKEN}`);
    expect(byTestId("unsubscribe-already").textContent).toContain("You're already unsubscribed.");
    expect(byTestId("unsubscribe-confirm")).toBeNull();
  });

  it("handles invalid or tampered links without revealing anything", async () => {
    api.get.mockResolvedValue({ data: { status: "invalid" } });
    await render("/unsubscribe?token=v1.tampered.token");
    const box = byTestId("unsubscribe-invalid");
    expect(box.textContent).toContain("This link isn't working.");
    expect(box.querySelector('a[href^="mailto:hello@tinyexplorersbda.com"]')).not.toBeNull();
  });

  it("treats a missing token as an invalid link without calling the API", async () => {
    await render("/unsubscribe");
    expect(byTestId("unsubscribe-invalid")).not.toBeNull();
    expect(api.get).not.toHaveBeenCalled();
  });

  it("shows an error and lets the person retry when the request fails", async () => {
    api.get.mockResolvedValue({ data: { status: "subscribed" } });
    api.post.mockRejectedValueOnce(new Error("network"));
    await render(`/unsubscribe?token=${TOKEN}`);
    await confirm();
    expect(byTestId("unsubscribe-error").textContent).toContain("Something went wrong");
    api.post.mockResolvedValue({ data: { success: true, status: "unsubscribed" } });
    await confirm();
    expect(byTestId("unsubscribe-done")).not.toBeNull();
  });
});
