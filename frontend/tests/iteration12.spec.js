import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { randomUUID, randomBytes } from "node:crypto";
import { execFileSync } from "node:child_process";

const credentials = JSON.parse(readFileSync(process.env.EDU_BUFFER_CREDENTIALS || "../.local/demo-credentials.json", "utf8"));

async function login(request, login) {
  expect((await request.post("/api/auth/login", { data: { login, password: credentials[login] } })).status()).toBe(200);
}

test("Ограничитель входа, CSRF, размеры запросов и доступ к аудиту", async ({ request, playwright }) => {
  const username = "unknown." + randomUUID();
  for (let i = 0; i < 8; i++) {
    expect((await request.post("/api/auth/login", { data: { login: username, password: "invalid" } })).status()).toBe(401);
  }
  const blocked = await request.post("/api/auth/login", { data: { login: username, password: "invalid" } });
  expect(blocked.status()).toBe(429);
  expect(blocked.headers()["retry-after"]).toBe("300");
  expect((await request.post("/api/auth/login", { data: "x".repeat(5000) })).status()).toBe(413);
  expect((await request.post("/api/auth/login", { data: { login: "' OR 1=1 --", password: "invalid" } })).status()).toBe(401);
  await login(request, "responsible.demo");
  const csrf = await request.post("/api/auth/logout", { headers: { Origin: "https://unapproved.invalid" } });
  expect(csrf.status()).toBe(403);
  expect((await request.get("/api/auth/me")).status()).toBe(200);
  expect((await request.get("/api/admin/access-audit")).status()).toBe(200);
  const teacher = await playwright.request.newContext({ baseURL: test.info().project.use.baseURL });
  try {
    await login(teacher, "teacher.demo");
    const denied = await teacher.get("/api/admin/access-audit");
    expect(denied.status()).toBe(403);
    expect(denied.headers()["cache-control"]).toBe("no-store");
    expect(denied.headers()["x-content-type-options"]).toBe("nosniff");
  } finally { await teacher.dispose(); }
});

test("Рабочие экраны на 360/390/768/1440, фокус и исходящие запросы", async ({ page }) => {
  const origin = new URL(test.info().project.use.baseURL).origin;
  const outgoing = [];
  await page.route("**/*", async route => {
    if (new URL(route.request().url()).origin !== origin) {
      outgoing.push(route.request().url());
      await route.abort();
    } else await route.continue();
  });
  await page.goto("/login");
  await page.keyboard.press("Tab");
  expect(await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle)).not.toBe("none");
  await page.getByLabel("Логин", { exact: true }).fill("teacher.demo");
  await page.getByLabel("Пароль", { exact: true }).fill(credentials["teacher.demo"]);
  await page.getByRole("button", { name: "Войти в личный кабинет" }).click();
  await expect(page).not.toHaveURL(/\/login$/);
  for (const width of [360, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    for (const path of ["/", "/schedule?date=2026-12-15&view=list", "/modules/M1", "/modules/M1/materials/documents"]) {
      await page.goto(path);
      await expect(page.locator("main h1")).toBeVisible();
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
  }
  expect(outgoing).toEqual([]);
});


test("Аудит выдачи и отзыва, запрещённая подмена роли", async ({ request }) => {
  await login(request, "responsible.demo");
  const form = {
    login: "security." + randomUUID().slice(0, 12), password: randomBytes(20).toString("base64url"),
    display_name: "Проверка аудита", module_id: "M1",
    expires_on: new Date(Date.now() + 86400000 * 14).toISOString().slice(0, 10),
  };
  expect((await request.post("/api/admin/accounts", { data: { ...form, role: "responsible" } })).status()).toBe(422);
  const created = await request.post("/api/admin/accounts", { data: form });
  expect(created.status()).toBe(201);
  const { id } = await created.json();
  try {
    expect((await request.post("/api/admin/accounts/" + id + "/revoke")).status()).toBe(200);
    const result = await request.get("/api/admin/access-audit");
    expect(result.status()).toBe(200);
    const events = (await result.json()).filter(row => row.account_id === id);
    expect(events.map(row => row.action)).toEqual(["revoked", "created"]);
    for (const row of events) {
      expect(row.actor_id).toMatch(/^[a-f0-9-]{36}$/);
      expect(row.operator_name).toBeNull();
      expect(JSON.stringify(row)).not.toContain(form.password);
    }
  } finally {
    if (!process.env.EDU_BUFFER_TEST_DATABASE_URL) throw Error("Missing fixture DB");
    expect(id).toMatch(/^[a-f0-9-]{36}$/);
    execFileSync(process.env.EDU_BUFFER_PSQL || "psql", [process.env.EDU_BUFFER_TEST_DATABASE_URL, "-v", "ON_ERROR_STOP=1", "-c",
      "DELETE FROM access_audit WHERE account_id='" + id + "'; DELETE FROM accounts WHERE id='" + id + "';"], { stdio: "pipe" });
  }
});
