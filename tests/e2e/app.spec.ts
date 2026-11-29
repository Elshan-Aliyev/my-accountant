// UI tests on the synthetic demo ledger: run with `npx playwright test` (see playwright.config.ts).
import { expect, test, type Page } from "@playwright/test";

const sidebar = (page: Page) => page.getByRole("navigation", { name: "Main" });

async function open(page: Page, link: string) {
  await sidebar(page).getByRole("link", { name: link, exact: false }).first().click();
}

async function openTab(page: Page, link: string, tab: string) {
  await open(page, link);
  await page.getByRole("navigation", { name: link }).getByRole("link", { name: tab }).click();
}

async function ready(page: Page) {
  await page.goto("/");
  await expect(page.getByText("Local service connected")).toBeVisible();
}

const register = (page: Page) => page.getByRole("region", { name: "Transaction register" });

test.beforeEach(async ({ page }) => { await ready(page); });

test("the register lists the whole ledger and search narrows it", async ({ page }) => {
  await open(page, "Transactions");
  await expect(page.getByText(/All 840 transactions/)).toBeVisible();
  await page.getByRole("searchbox", { name: "Search descriptions" }).fill("toronto hydro");
  await expect(page.getByText(/Showing 23 transactions/)).toBeVisible();
  await expect(register(page).getByRole("row")).toHaveCount(24); // header + 23
});

test("choosing a category and saving it updates the ledger", async ({ page }) => {
  await open(page, "Transactions");
  await page.getByRole("combobox", { name: "Show category" }).selectOption({ label: "Uncategorized only" });
  await expect(page.getByText(/Showing 138 transactions/)).toBeVisible();
  const first = register(page).getByRole("combobox", { name: /^Expense category for/ }).first();
  await first.selectOption({ label: "Groceries" });
  page.once("dialog", (dialog) => void dialog.accept());  // "Save 1 category change?"
  await expect(page.getByRole("region", { name: "Unsaved changes" })).toBeVisible();
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText(/Showing 137 transactions/)).toBeVisible();
});

test("a transaction can be flagged for review and found again", async ({ page }) => {
  await open(page, "Transactions");
  const flag = register(page).getByRole("button", { name: /^Flag for review/ }).first();
  await flag.click();
  await expect(register(page).getByRole("button", { name: /^Clear review flag/ })).toHaveCount(1);
  await page.getByRole("button", { name: "Flagged", exact: true }).click();
  await expect(page.getByText(/Showing 1 transaction\b/)).toBeVisible();
});

test("charts compare this year with last year", async ({ page }) => {
  await openTab(page, "Reports", "Overview");
  await expect(page.getByText("Money out", { exact: true }).first()).toBeVisible();
  await expect(page.getByText(/40,192\.90/).first()).toBeVisible();
  await expect(page.getByText("Money out by category")).toBeVisible();
});

test("the category summary totals every posted transaction", async ({ page }) => {
  await openTab(page, "Reports", "By category");
  await page.getByRole("group", { name: "Date range" }).getByRole("button", { name: "All dates" }).click();
  const total = page.getByRole("row", { name: /^Total/ }).first();
  await expect(total).toContainText("840");
});

test("settings: accounts are listed and a category can be added", async ({ page }) => {
  await open(page, "Settings");
  await expect(page.getByText("Demo Chequing")).toBeVisible();
  await page.getByRole("navigation", { name: "Settings" }).getByRole("link", { name: "Categories", exact: true }).click();
  await page.getByPlaceholder("e.g. Office supplies").fill("Pet care");
  await page.getByRole("button", { name: "Add category" }).click();
  await expect(page.getByText("Pet care", { exact: true })).toBeVisible();
});

test("preferences explain that updates come from the desktop app", async ({ page }) => {
  await open(page, "Settings");
  await page.getByRole("navigation", { name: "Settings" }).getByRole("link", { name: "Preferences" }).click();
  await expect(page.getByText("Updates are installed from the Windows desktop app.")).toBeVisible();
});

test("the sidebar stays in view while the page scrolls", async ({ page }) => {
  await open(page, "Transactions");
  await page.mouse.wheel(0, 3000);
  await expect(sidebar(page).getByRole("link", { name: /Settings/ }).first()).toBeInViewport();
});

for (const width of [1024, 1280]) {
  test(`no sideways scrolling at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await open(page, "Transactions");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });
}
