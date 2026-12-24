import { test, expect } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { randomUUID, randomBytes } from "node:crypto";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

const credentials = JSON.parse(readFileSync(process.env.EDU_BUFFER_CREDENTIALS || "../.local/demo-credentials.json", "utf8"));
const artifacts = resolve(process.env.EDU_BUFFER_ITERATION1_ARTIFACTS || "../artifacts/iteration-1");
mkdirSync(artifacts, { recursive: true });
const createdIds = [];

const teacherForm = (changes = {}) => ({
  login: "e2e." + randomUUID().slice(0, 12),
  display_name: "Тестовый преподаватель",
  password: randomBytes(20).toString("base64url"),
  expires_on: new Date(Date.now() + 86400000 * 14).toISOString().slice(0, 10),
  module_id: "M1",
  ...changes,
});

async function loginUI(page, login, password = credentials[login]) {
  await page.goto("/login");
  await page.getByLabel("Логин", { exact: true }).fill(login);
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Войти в личный кабинет" }).click();
  await expect(page).not.toHaveURL(/\/login$/);
}

async function loginAPI(request, login, password = credentials[login]) {
  const response = await request.post("/api/auth/login", { data: { login, password } });
  expect(response.status()).toBe(200);
  const cookie = response.headers()["set-cookie"];
  expect(cookie).toContain("HttpOnly");
  expect(cookie).toContain("SameSite=strict");
  return response.json();
}

async function register(request, form) {
  const response = await request.post("/api/admin/accounts", { data: form });
  expect(response.status()).toBe(201);
  const data = await response.json();
  createdIds.push(data.id);
  return data;
}

async function assertLessons(page, ids) {
  await expect(page.locator("[data-lesson-id]")).toHaveCount(ids.length);
  for (const id of ids) await expect(page.locator("[data-lesson-id='" + id + "']")).toBeVisible();
  await expect(page.locator("[data-lesson-id='L4']")).toHaveCount(0);
}

async function noOverflow(page) {
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test.afterEach(() => {
  const dsn = process.env.EDU_BUFFER_TEST_DATABASE_URL;
  if (!dsn || createdIds.length === 0) return;
  // IDs are generated only by this run. Keep the ordinary demonstration accounts intact.
  execFileSync(process.env.EDU_BUFFER_PSQL || "psql", [
    dsn, "-v", "ON_ERROR_STOP=1", "-c",
    "DELETE FROM accounts WHERE id IN (" + createdIds.map((id) => "'" + id + "'::uuid").join(",") + ")",
  ], { stdio: "pipe" });
  createdIds.length = 0;
});

test("AC-01 · выдача учётки, меню, памятка, отзыв открытой сессии", async ({ browser, page }) => {
  await loginUI(page, "responsible.demo");
  await expect(page.getByRole("heading", { name: "Учётные записи преподавателей" })).toBeVisible();
  await page.getByRole("button", { name: "Создать учётку" }).click();
  const form = teacherForm();
  await page.getByLabel("Имя преподавателя").fill(form.display_name);
  await page.getByLabel("Логин", { exact: true }).fill(form.login);
  await page.getByLabel("Временный пароль", { exact: true }).fill(form.password);
  await page.getByLabel("Доступ включительно до").fill(form.expires_on);
  await page.getByLabel("Поиск по названию").fill("Вайб-кодинг");
  await page.getByLabel("Модуль", { exact: true }).selectOption("M1");
  await page.getByRole("button", { name: "Создать учётную запись" }).click();
  await expect(page.getByRole("status").filter({ hasText: form.login })).toBeVisible();
  const account = (await (await page.request.get("/api/admin/accounts")).json()).find((item) => item.login === form.login);
  expect(account.module_id).toBe("M1");
  createdIds.push(account.id);
  const context = await browser.newContext({ baseURL: test.info().project.use.baseURL });
  const teacher = await context.newPage();
  await loginUI(teacher, form.login, form.password);
  await expect(teacher.getByRole("heading", { name: "Добрый день, Тестовый!" })).toBeVisible();
  await expect(teacher.locator(".upcoming-row")).toHaveCount(3);
  await expect(teacher.locator(".module-preview .chip")).toHaveCount(2);
  await teacher.getByRole("button", { name: "Раскрыть меню" }).click();
  await expect(teacher.getByRole("navigation", { name: "Основная навигация" }).getByText("Расписание", { exact: true })).toBeVisible();
  await teacher.getByRole("button", { name: "Свернуть меню" }).click();
  await expect(teacher.getByRole("button", { name: "Раскрыть меню" })).toBeVisible();
  await teacher.getByRole("link", { name: /Подготовить план/ }).click();
  await expect(teacher.getByRole("heading", { name: "Вайб-кодинг и AI-инструменты разработки" })).toBeVisible();
  const target = page.locator("[data-account-login='" + form.login + "']");
  await target.getByRole("button", { name: "Отозвать доступ" }).click();
  await target.getByRole("button", { name: "Подтвердить отзыв" }).click();
  await expect(target.getByText("Отозван", { exact: true })).toBeVisible();
  expect((await teacher.request.get("/api/auth/me")).status()).toBe(401);
  await teacher.getByRole("link", { name: "Расписание", exact: true }).click();
  await expect(teacher).toHaveURL(/\/login$/);
  await expect(teacher.getByText(/Доступ завершён|Требуется вход/)).toBeVisible();
  await context.close();
});

test("AC-02 · календарь, фильтры, карточка и возврат к 17 декабря", async ({ page }) => {
  await loginUI(page, "teacher.demo");
  await page.goto("/schedule?date=2026-12-15&view=list");
  await assertLessons(page, ["L1", "L2"]);
  await page.getByRole("button", { name: "День", exact: true }).click();
  await assertLessons(page, ["L1", "L2"]);
  await page.getByRole("button", { name: "Неделя", exact: true }).click();
  await assertLessons(page, ["L1", "L2", "L3"]);
  await page.getByRole("button", { name: "Месяц", exact: true }).click();
  await assertLessons(page, ["L1", "L2", "L3"]);
  await page.getByRole("button", { name: /Открыть день 17 декабря/ }).click();
  await assertLessons(page, ["L3"]);
  await page.locator("[data-lesson-id='L3']").click();
  const dialog = page.getByRole("dialog", { name: "Карточка занятия" });
  await expect(dialog.getByRole("heading", { name: "Вайб-кодинг и AI-инструменты разработки", exact: true })).toBeVisible();
  await expect(dialog.getByText("3. Защита проекта", { exact: true })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Закрыть карточку занятия" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(dialog.getByRole("link", { name: /Вайб-кодинг/ })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Вайб-кодинг и AI-инструменты разработки" })).toBeVisible();
  await expect(page.locator(".plan-row")).toHaveCount(3);
  await page.getByRole("link", { name: "К занятию" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByLabel("Выбрать дату")).toHaveValue("2026-12-17");
  await expect(page.getByRole("button", { name: "День", exact: true })).toHaveAttribute("aria-pressed", "true");
  await page.getByLabel("Выбрать дату").fill("2026-12-15");
  await page.getByRole("button", { name: "Общее", exact: true }).click();
  await page.getByLabel("Группа", { exact: true }).selectOption("G2");
  await assertLessons(page, ["L2"]);
  await expect(page.getByLabel("Группа", { exact: true }).locator("option[value='G3']")).toHaveCount(0);
  await page.getByLabel("Выбрать дату").fill("2026-12-16");
  await expect(page.getByText("На эту дату нет занятий")).toBeVisible();
  await expect(page.getByRole("button", { name: "К ближайшей паре" })).toBeVisible();
});

test("AC-10 · прямые API-запросы, создание назначений и границы групп", async ({ playwright }) => {
  const teacher = await playwright.request.newContext({ baseURL: test.info().project.use.baseURL });
  const responsible = await playwright.request.newContext({ baseURL: test.info().project.use.baseURL });
  const limited = await playwright.request.newContext({ baseURL: test.info().project.use.baseURL });
  try {
    await loginAPI(teacher, "teacher.demo");
    await loginAPI(responsible, "responsible.demo");
    expect((await teacher.get("/api/modules")).status()).toBe(200);
    expect((await (await teacher.get("/api/modules")).json()).map((m) => m.id)).toEqual(["M1"]);
    for (const endpoint of ["/api/modules/M2", "/api/lessons/L4"]) expect((await teacher.get(endpoint)).status()).toBe(404);
    for (const endpoint of ["/api/admin/accounts", "/api/admin/catalog"]) expect((await teacher.get(endpoint)).status()).toBe(403);
    expect((await teacher.post("/api/admin/accounts", { data: teacherForm({ module_id: "M2" }) })).status()).toBe(403);
    expect((await responsible.post("/api/admin/accounts", { data: teacherForm({ group_ids: ["G3"] }) })).status()).toBe(422);
    expect((await responsible.post("/api/admin/accounts", { data: teacherForm({ lesson_ids: ["L4"] }) })).status()).toBe(422);
    for (const mode of ["mine", "all"]) {
      const response = await teacher.get("/api/schedule", { params: { selected_date: "2026-12-15", view: "month", mode } });
      const data = await response.json();
      expect(data.lessons.map((l) => l.id)).toEqual(["L1", "L2", "L3"]);
      expect(data.groups.map((g) => g.id)).toEqual(["G1", "G2"]);
      expect(data.teachers.map((t) => t.id)).toEqual(["T1"]);
    }
    const foreignFilter = await (await teacher.get("/api/schedule?mode=all&view=month&group_id=G3")).json();
    expect(foreignFilter.lessons).toEqual([]);
    expect((await responsible.get("/api/modules/M2")).status()).toBe(200);
    const form = teacherForm({ group_ids: ["G1"], lesson_ids: ["L3"] });
    const account = await register(responsible, form);
    await loginAPI(limited, form.login, form.password);
    expect((await limited.get("/api/lessons/L1")).status()).toBe(404);
    expect((await limited.get("/api/lessons/L2")).status()).toBe(404);
    expect((await limited.get("/api/lessons/L3")).status()).toBe(200);
    const module = await (await limited.get("/api/modules/M1")).json();
    expect(module.groups.map((g) => g.id)).toEqual(["G1"]);
    expect(module.plan.map((row) => row.plan_row_id)).toEqual(["P3"]);
    expect((await teacher.post("/api/admin/accounts/" + account.id + "/revoke")).status()).toBe(403);
    expect((await responsible.post("/api/admin/accounts/" + account.id + "/revoke", { headers: { Origin: "https://example.invalid" } })).status()).toBe(403);
    expect((await responsible.post("/api/admin/accounts/" + account.id + "/revoke")).status()).toBe(200);
    expect((await limited.get("/api/auth/me")).status()).toBe(401);
  } finally {
    await teacher.dispose(); await responsible.dispose(); await limited.dispose();
  }
});

test("FR-01 · истечение срока и общий отказ при неверном пароле", async ({ playwright }) => {
  const dsn = process.env.EDU_BUFFER_TEST_DATABASE_URL;
  test.skip(!dsn, "Нужен URL локальной тестовой PostgreSQL");
  const responsible = await playwright.request.newContext({ baseURL: test.info().project.use.baseURL });
  const teacher = await playwright.request.newContext({ baseURL: test.info().project.use.baseURL });
  try {
    await loginAPI(responsible, "responsible.demo");
    const form = teacherForm();
    const account = await register(responsible, form);
    await loginAPI(teacher, form.login, form.password);
    const invalid = await teacher.post("/api/auth/login", { data: { login: form.login, password: "invalid-password" } });
    expect(invalid.status()).toBe(401);
    execFileSync(process.env.EDU_BUFFER_PSQL || "psql", [dsn, "-v", "ON_ERROR_STOP=1", "-c",
      "UPDATE accounts SET expires_at = now() - interval '1 second' WHERE id = '" + account.id + "'::uuid"], { stdio: "pipe" });
    expect((await teacher.get("/api/auth/me")).status()).toBe(401);
    expect((await teacher.post("/api/auth/login", { data: { login: form.login, password: form.password } })).status()).toBe(403);
  } finally { await responsible.dispose(); await teacher.dispose(); }
});

test("AC-10 · ширины 360, 390, 768, 1440 и снимки календаря", async ({ page }) => {
  await loginUI(page, "teacher.demo");
  for (const width of [360, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: width === 1440 ? 1120 : 900 });
    for (const view of ["list", "day", "week", "month"]) {
      await page.goto("/schedule?date=2026-12-15&view=" + view);
      await expect(page.getByTestId("calendar-" + view)).toBeVisible();
      await noOverflow(page);
      if ((width === 390 && view === "list") || (width === 1440 && view === "week")) {
        await page.screenshot({ path: artifacts + "/schedule-" + width + ".png", fullPage: true, animations: "disabled" });
      }
    }
    await page.goto("/modules/M1");
    await expect(page.locator(".plan-row")).toHaveCount(3);
    await noOverflow(page);
    if (width === 1440) await page.screenshot({ path: artifacts + "/module-1440.png", fullPage: true, animations: "disabled" });
    await page.goto("/schedule?date=2026-12-15&view=list&lesson=L1");
    await expect(page.getByRole("dialog").getByRole("heading", { name: "Пр. Вайб-кодинг и AI-инструменты разработки", exact: true })).toBeVisible();
    await expect(page.getByRole("dialog").getByText("1. Постановка задачи", { exact: true })).toBeVisible();
    await noOverflow(page);
    if (width === 390) await page.screenshot({ path: artifacts + "/lesson-390.png", animations: "disabled" });
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
  }
});

test("AC-10 · кабинет ответственного на телефоне и компьютере", async ({ page }) => {
  await loginUI(page, "responsible.demo");
  for (const width of [360, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: width === 1440 ? 1120 : 900 });
    await page.getByRole("button", { name: "Создать учётку" }).click();
    await expect(page.getByRole("heading", { name: "Новая учётная запись" })).toBeVisible();
    await page.getByLabel("Модуль", { exact: true }).selectOption("M1");
    await noOverflow(page);
    if (width === 1440) await page.screenshot({ path: artifacts + "/issue-access-1440.png", fullPage: true, animations: "disabled" });
    await page.getByRole("button", { name: "Закрыть форму" }).click();
    await noOverflow(page);
  }
});

test("FR-06 · возврат восстанавливает прокрутку недели на телефоне", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 700 });
  await loginUI(page, "teacher.demo");
  await page.goto("/schedule?date=2026-12-15&view=week&mode=all&group=G1");
  await assertLessons(page, ["L1", "L3"]);
  const target = page.locator("[data-lesson-id='L1']");
  await target.scrollIntoViewIfNeeded();
  const before = await page.evaluate(() => ({
    y: window.scrollY,
    x: document.querySelector(".timeline-scroll").scrollLeft,
  }));
  expect(before.y).toBeGreaterThan(0);
  await target.click();
  await page.getByRole("dialog").getByRole("link", { name: /Вайб-кодинг/ }).click();
  await page.getByRole("link", { name: "К занятию" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByLabel("Выбрать дату")).toHaveValue("2026-12-15");
  await expect(page.getByLabel("Группа", { exact: true })).toHaveValue("G1");
  await expect(page.getByRole("button", { name: "Неделя", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect.poll(async () => Math.abs(await page.evaluate(() => window.scrollY) - before.y)).toBeLessThan(10);
  await expect.poll(async () => Math.abs(await page.locator(".timeline-scroll").evaluate((el) => el.scrollLeft) - before.x)).toBeLessThan(10);
});
