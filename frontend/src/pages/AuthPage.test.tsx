import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

function jsonResponse(body: unknown, status = 200) {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("authentication flow", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("shows the login form when setup is complete", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/setup-status")) return jsonResponse({ needs_setup: false });
      if (url.endsWith("/auth/me")) return jsonResponse({ error: { code: "unauthorized", message: "Authentication required" } }, 401);
      return jsonResponse({});
    });
    render(<App />);
    expect(await screen.findByRole("heading", { name: /sign in to apimon/i })).toBeInTheDocument();
    expect(screen.getByLabelText(/work email/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/^password$/i)).toBeInTheDocument();
  });

  it("shows first-run setup and submits a new owner account", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/auth/setup-status")) return jsonResponse({ needs_setup: true });
      if (url.endsWith("/auth/setup") && init?.method === "POST") {
        return jsonResponse(
          {
            user: { id: "1", name: "Owner", email: "owner@example.com", role: "owner", is_active: true, totp_enabled: false, created_at: "", last_login_at: null },
            csrf_token: "csrf-1",
          },
          201,
        );
      }
      return jsonResponse({});
    });
    render(<App />);
    expect(await screen.findByRole("heading", { name: /create your admin account/i })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/full name/i), "Owner");
    await userEvent.type(screen.getByLabelText(/work email/i), "owner@example.com");
    await userEvent.type(screen.getByLabelText(/^password$/i), "correct horse battery");
    await userEvent.type(screen.getByLabelText(/confirm password/i), "correct horse battery");
    await userEvent.click(screen.getByRole("button", { name: /create account/i }));
    await waitFor(() => expect(screen.getByRole("heading", { name: /connect your api repository/i })).toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/auth/setup"), expect.objectContaining({ method: "POST" }));
  });

  it("shows a clear error when login fails", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/setup-status")) return jsonResponse({ needs_setup: false });
      if (url.endsWith("/auth/me")) return jsonResponse({ error: { code: "unauthorized", message: "Authentication required" } }, 401);
      if (url.endsWith("/auth/login")) return jsonResponse({ error: { code: "invalid_credentials", message: "Invalid email or password" } }, 401);
      return jsonResponse({});
    });
    render(<App />);
    await userEvent.type(await screen.findByLabelText(/work email/i), "owner@example.com");
    await userEvent.type(screen.getByLabelText(/^password$/i), "wrong password");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/invalid email or password/i);
  });
});
