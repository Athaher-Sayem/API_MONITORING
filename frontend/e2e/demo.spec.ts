import { expect, test } from "@playwright/test";

/**
 * These E2E tests run against a live `apimon demo` workspace (auto-login demo owner):
 *   apimon demo --port 8091 --no-browser --reset --data-dir .e2e-demo
 */
test.describe("APIMon demo workspace", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible({ timeout: 20_000 });
  });

  test("overview shows KPIs, charts, and theme toggle persists", async ({ page }) => {
    await expect(page.getByRole("heading", { name: "Overview", exact: true })).toBeVisible();
    await expect(page.getByText("Partial degradation").first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "Slowest endpoints", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Recent incidents", exact: true })).toBeVisible();
    const before = await page.locator("html").getAttribute("data-theme");
    const toggle = page.getByRole("button", { name: /theme.*switch theme/i }).first();
    await toggle.click();
    const after = await page.locator("html").getAttribute("data-theme");
    expect(after).not.toBe(before);
    await page.reload();
    await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-theme", after || "dark");
  });

  test("command palette navigates to endpoints and endpoint detail shows tabs", async ({ page }) => {
    await page.getByRole("button", { name: /search endpoints, incidents, settings/i }).click();
    await page.getByPlaceholder("Type a command or search…").fill("endpoints");
    await page.locator("[cmdk-item]").filter({ hasText: "Endpoints" }).first().click();
    await expect(page.getByRole("heading", { name: "Endpoints", exact: true })).toBeVisible();
    await expect(page.getByText("60 endpoints in the API catalog").first()).toBeVisible();
    const firstEndpoint = page.locator('a[href^="/endpoints/"]').first();
    await firstEndpoint.click();
    await expect(page.getByRole("tab", { name: "Request History" })).toBeVisible();
    await page.getByRole("tab", { name: "Request History" }).click();
    await expect(page.getByText("Export CSV")).toBeVisible();
    await page.getByRole("tab", { name: "Source" }).click();
    await expect(page.getByText("Discovery source")).toBeVisible();
  });

  test("alerts page shows rules, channels, history and opens the rule builder", async ({ page }) => {
    await page.goto("/alerts");
    await expect(page.getByRole("heading", { name: "Alerts" })).toBeVisible();
    await expect(page.getByText("Endpoint is down").first()).toBeVisible();
    await page.getByRole("button", { name: /new rule/i }).click();
    await expect(page.getByText("Rule sentence")).toBeVisible();
    await page.getByRole("button", { name: "Cancel" }).click();
    await page.getByRole("tab", { name: "Channels" }).click();
    await expect(page.getByText("On-call webhook")).toBeVisible();
    await expect(page.getByText("demo-hmac-secret")).toHaveCount(0);
    await page.getByRole("tab", { name: "History" }).click();
    await expect(page.getByText("Deliveries").or(page.locator("table"))).toBeVisible();
  });

  test("incident detail shows timeline, notes and actions", async ({ page }) => {
    await page.goto("/incidents");
    await expect(page.getByRole("heading", { name: "Incidents" })).toBeVisible();
    await page.getByText("Catalog search latency degraded").first().click();
    await expect(page.getByRole("heading", { name: "Catalog search latency degraded" })).toBeVisible();
    await page.getByRole("heading", { name: "Timeline" }).waitFor();
    await expect(page.getByRole("heading", { name: "Affected endpoints" })).toBeVisible();
    await expect(page.getByText("Search index rebuild is running")).toBeVisible();
    await expect(page.getByText("Latency during the incident window")).toBeVisible();
  });

  test("discovery page reviews seeded URL scan, filters diffs and expands evidence", async ({ page }) => {
    await page.goto("/discovery");
    await expect(page.getByRole("heading", { name: "Discovery", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Discover APIs from a website URL" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Scope & continuous discovery" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Review discovered APIs" })).toBeVisible();
    await expect(page.getByText("Domain verified").first()).toBeVisible();
    const table = page.locator("table").first();
    await expect(table.getByText("/api/v1/reviews").first()).toBeVisible();
    await page.getByRole("button", { name: /^In catalog\s*2$/ }).click();
    await expect(table.getByText("/api/v1/products", { exact: false }).first()).toBeVisible();
    await expect(table.getByText("/api/v1/wishlist")).toHaveCount(0);
    await table.getByRole("button", { name: /evidence/i }).first().click();
    await expect(page.getByText("Baseline & response shape")).toBeVisible();
    await expect(page.getByText("OpenAPI operation from /openapi.json").first()).toBeVisible();
    await page.getByRole("button", { name: /^New\s*5$/ }).click();
    await expect(table.getByText("/api/v1/wishlist")).toBeVisible();
    await expect(table.getByText("Write · paused").first()).toBeVisible();
  });

  test("maintenance, reports, settings and public status page render", async ({ page }) => {
    await page.goto("/maintenance");
    await expect(page.getByRole("heading", { name: "Maintenance" })).toBeVisible();
    await page.goto("/reports");
    await expect(page.getByRole("heading", { name: "Reports" })).toBeVisible();
    await expect(page.getByText("Endpoint SLA and performance")).toBeVisible();
    await expect(page.getByRole("link", { name: "CSV" })).toBeVisible();
    await page.goto("/settings");
    await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
    await page.getByRole("tab", { name: "License" }).click();
    await expect(page.getByText("Trial", { exact: true }).first()).toBeVisible();
    await page.goto("/real-traffic");
    await expect(page.getByRole("heading", { name: "Real Traffic", exact: true })).toBeVisible();
    await expect(page.getByText("Install the SDK in your app")).toBeVisible();
    await page.getByRole("tab", { name: "Plain PHP" }).click();
    await expect(page.getByRole("link", { name: "Download apimon.php" })).toBeVisible();
    await expect(page.locator("pre").filter({ hasText: "apimon_install" })).toBeVisible();
    await expect(page.getByText("This ingest URL points to")).toBeVisible();
  });
});
