import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { HelmetProvider } from "react-helmet-async";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import SiteLayout, { useEnroll } from "./layout/SiteLayout";
import EnrollmentModal from "./EnrollmentModal";
import api from "../lib/api";

jest.mock("../lib/api", () => ({ __esModule: true, default: { post: jest.fn() } }));
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

const byTestId = (id) => document.querySelector(`[data-testid="${id}"]`);

// React tracks controlled values via the native setter, so set it that way.
function setValue(element, value) {
  const proto = Object.getPrototypeOf(element);
  const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
  act(() => {
    setter.call(element, value);
    element.dispatchEvent(new Event(element.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  });
}

function fillAllFields() {
  setValue(byTestId("enrollment-parent-name"), "Jane Doe");
  setValue(byTestId("enrollment-email"), "jane@example.com");
  setValue(byTestId("enrollment-phone"), "+1 441 234 5678");
  setValue(byTestId("enrollment-child-age"), "2 years");
  setValue(byTestId("enrollment-start-date"), "September 2027");
  setValue(byTestId("enrollment-message"), "Our son loves books.");
}

async function submit() {
  await act(async () => {
    byTestId("enrollment-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  });
}

function mount(element) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => root.render(element));
  return () => act(() => root.unmount());
}

// A page that wires the enrollment opener straight to onClick, as the footer,
// Programs section and Adventures page do (React passes the click event).
function PageWithEnrollButton() {
  const openEnroll = useEnroll();
  return (
    <button type="button" data-testid="open-enroll" onClick={openEnroll}>
      Enroll
    </button>
  );
}

describe("Enrollment inquiry", () => {
  let unmount;
  const consoleError = jest.spyOn(console, "error");

  beforeEach(() => {
    consoleError.mockImplementation(() => {});
    api.post.mockReset();
    // Serialise like axios does: an unserialisable payload must fail the test.
    api.post.mockImplementation(async (_url, payload) => {
      JSON.stringify(payload);
      return { data: { message: "Inquiry received." } };
    });
  });

  afterEach(() => {
    unmount();
    document.body.innerHTML = "";
  });

  afterAll(() => consoleError.mockRestore());

  it("submits when opened from a button that passes its click event", async () => {
    unmount = mount(
      <HelmetProvider>
        <MemoryRouter>
          <Routes>
            <Route element={<SiteLayout />}>
              <Route path="/" element={<PageWithEnrollButton />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </HelmetProvider>
    );
    await act(async () => byTestId("open-enroll").click());
    fillAllFields();
    await submit();

    expect(api.post).toHaveBeenCalledTimes(1);
    const [url, payload] = api.post.mock.calls[0];
    expect(url).toBe("/enrollment");
    expect(typeof payload.program).toBe("string"); // was the click event before the fix
    expect(payload).toEqual({
      parent_name: "Jane Doe",
      email: "jane@example.com",
      phone: "+1 441 234 5678",
      child_age: "2 years",
      program: "Infant Care (6–18 mo)",
      start_date: "September 2027",
      message: "Our son loves books.",
    });
    expect(byTestId("enrollment-success")).not.toBeNull();
  });

  it("still preselects a program passed by name", async () => {
    unmount = mount(<EnrollmentModal open onOpenChange={() => {}} program="Preschool (3–5 yr)" />);
    fillAllFields();
    await submit();
    expect(api.post.mock.calls[0][1].program).toBe("Preschool (3–5 yr)");
  });

  it("ignores a non-string program", async () => {
    unmount = mount(<EnrollmentModal open onOpenChange={() => {}} program={{ type: "click", target: {} }} />);
    fillAllFields();
    await submit();
    expect(typeof api.post.mock.calls[0][1].program).toBe("string");
  });

  it("makes no response-time promise", () => {
    unmount = mount(<EnrollmentModal open onOpenChange={() => {}} />);
    expect(document.body.textContent).not.toMatch(/business day/i);
  });
});
