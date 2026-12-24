import { test, expect } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { randomBytes, randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";
import { lessonTheme, lessonTitle } from "../src/features/schedule/lessonLabels.js";

const credentials = JSON.parse(readFileSync(process.env.EDU_BUFFER_CREDENTIALS || "../.local/demo-credentials.json", "utf8"));
const artifacts = resolve(process.env.EDU_BUFFER_ITERATION2_ARTIFACTS || "../artifacts/iteration-2");
mkdirSync(artifacts, { recursive: true });
const baseURL = process.env.EDU_BUFFER_URL || "http://127.0.0.1:5173";

async function loginUI(page, login, password = credentials[login]) {
  await page.goto("/login");
  await page.getByLabel("Логин", { exact: true }).fill(login);
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Войти в личный кабинет" }).click();
  await expect(page).not.toHaveURL(/\/login$/);
}

async function loginAPI(request, login, password = credentials[login]) {
  expect((await request.post("/api/auth/login", { data: { login, password } })).status()).toBe(200);
}

async function openJournal(page, lesson) {
  await page.goto("/schedule?date=" + lesson.date + "&view=list&lesson=" + lesson.id);
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: lessonTitle(lesson), exact: true })).toBeVisible();
  if (lessonTheme(lesson)) await expect(dialog.getByText(lessonTheme(lesson), { exact: true })).toBeVisible();
  await dialog.getByRole("link", { name: "Открыть журнал" }).click();
  await expect(page).toHaveURL(/\/lessons\/[^/]+\/journal/);
  await expect(page.getByRole("heading", { name: lesson.topic, level: 1 })).toBeVisible();
}

test("Итерация 2 · расписание, модуль и журнал Next по связанным ключам", async ({ page, playwright }) => {
  const responsible = await playwright.request.newContext({ baseURL });
  try {
    await loginAPI(responsible, "responsible.demo");
    const refreshed = await responsible.post("/api/admin/edu/refresh", { data: { month: "2026-12-01" } });
    expect((await refreshed.json()).status).toBe("ok");
  } finally {
    await responsible.dispose();
  }
  await loginUI(page, "teacher.demo");
  await page.goto("/schedule?date=2026-12-15&view=list");
  await expect(page.locator(".calendar-source").getByText("Образец API Edu", { exact: false })).toBeVisible();
  await expect(page.locator(".calendar-source").getByText("Последнее успешное чтение", { exact: false })).toBeVisible();
  await expect(page.locator("[data-lesson-id]")).toHaveCount(2);
  const lesson = await (await page.request.get("/api/lessons/L1")).json();
  expect(lesson.rasp_row_id).toBe("20001");
  expect(lesson.plan_external_id).toBe("71001");
  expect(lesson.group_external_id).toBe("30001");
  expect(lesson.calendar_title).toBe("Пр. Вайб-кодинг и AI-инструменты разработки");
  expect(lesson.calendar_theme).toBe("1. Постановка задачи");
  const card = page.locator("[data-lesson-id='L1']");
  await expect(card.getByRole("heading", { name: lesson.calendar_title, exact: true })).toBeVisible();
  await expect(card.getByText(lesson.calendar_theme, { exact: true })).toBeVisible();
  const module = await (await page.request.get("/api/modules/M1")).json();
  expect(module.external_id).toBe("70001");
  expect(module.plan.map(row => row.external_id)).toEqual(["71001","71002","71003"]);
  await openJournal(page, lesson);
  await expect(page.getByRole("heading", { name: "Состав группы · ИКС-1" })).toBeVisible();
  await expect(page.locator("[data-student-id]")).toHaveCount(3);
  const anna = page.locator("[data-student-id='60001']");
  const ilya = page.locator("[data-student-id='60002']");
  const eva = page.locator("[data-student-id='60003']");
  await expect(anna.getByText("Присутствовал", { exact: true })).toBeVisible();
  await expect(anna.locator("[data-mark-column='71001']")).toHaveText("0");
  await expect(ilya.getByText("Отсутствовал", { exact: true })).toBeVisible();
  await expect(ilya.locator("[data-mark-column='71001']")).toHaveText("8");
  await expect(eva.getByText("Не отмечено", { exact: true })).toBeVisible();
  await expect(eva.locator("[data-mark-column='71001']")).toHaveText("—");
  await page.getByRole("button", { name: "Обновить журнал" }).click();
  await expect(page.locator("[data-student-id]")).toHaveCount(3);
  await expect(page.getByText("Последнее успешное чтение", { exact: false })).toBeVisible();
  await page.getByRole("link", { name: "К занятию" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  const l2 = await (await page.request.get("/api/lessons/L2")).json();
  await openJournal(page, l2);
  await expect(page.getByRole("heading", { name: "Состав группы · ИКС-2" })).toBeVisible();
  await expect(page.locator("[data-student-id]")).toHaveCount(2);
  await expect(page.getByText("Анна Белова", { exact: true })).toHaveCount(0);
  expect((await page.request.get("/api/lessons/L4/journal")).status()).toBe(404);
  expect((await page.request.post("/api/admin/edu/refresh", { data: { month: "2026-12-01" } })).status()).toBe(403);
});

test("Итерация 7 · видимый прогресс обновления и проверка внешних соединений", async ({ page, context }) => {
  const origins = new Set();
  context.on("request", request => origins.add(new URL(request.url()).origin));
  await loginUI(page, "responsible.demo");
  const initial = await (await page.request.get("/api/admin/edu/status?month=2026-12-01")).json();
  let state = initial;
  let release;
  const finished = new Promise(resolve => { release = resolve; });
  await context.route("**/api/admin/edu/status?*", route => route.fulfill({ json: state }));
  await context.route("**/api/admin/edu/refresh", async route => {
    state = { ...initial, progress: { period: initial.period, phase: "modules", completed: 1, total: 3 } };
    await finished;
    await route.fulfill({ json: state });
  });
  try {
    await page.getByRole("button", { name: "Обновить из источника" }).click();
    await expect(page.getByText("Загрузка карточек модулей · 1 из 3")).toBeVisible();
    await expect(page.getByRole("button", { name: "Обновление…" })).toBeDisabled();
    await expect(page.getByText("Последнее успешное чтение", { exact: false })).toBeVisible();
    const another = await context.newPage();
    await another.goto("/access");
    await expect(another.getByText("Загрузка карточек модулей · 1 из 3")).toBeVisible();
    state = { ...initial, progress: null };
    release();
    await expect(page.getByRole("button", { name: "Обновить из источника" })).toBeEnabled();
    await expect(another.getByRole("button", { name: "Обновить из источника" })).toBeEnabled();
    expect([...origins]).toEqual([new URL(baseURL).origin]);
    await another.close();
  } finally {
    release();
  }
});

test("Итерация 2 · каталог ответственного, строки многогруппового события и сверка", async ({ playwright, page }) => {
  await loginUI(page, "responsible.demo");
  await expect(page.getByRole("heading", { name: "Источник данных Edu" })).toBeVisible();
  await page.getByRole("button", { name: "Обновить из источника" }).click();
  await expect(page.getByRole("button", { name: "Обновить из источника" })).toBeEnabled();
  await expect(page.getByText("Обновлено", { exact: true })).toBeVisible();
  await page.getByText("Требуется сверка · 1", { exact: true }).click();
  await expect(page.getByText(/Неоднозначная строка календаря для группы/)).toBeVisible();
  await page.screenshot({ path: artifacts + "/source-1440.png", fullPage: true, animations: "disabled" });
  const catalog = await (await page.request.get("/api/admin/catalog")).json();
  const module = catalog.find(m => m.external_id === "70003");
  expect(module).toBeTruthy();
  expect(module.lessons.length).toBe(3);
  const resolved = module.lessons.filter(l => l.rasp_row_id && !l.review_reason);
  expect(resolved.map(l=>[l.group_external_id,l.rasp_row_id]).sort()).toEqual([["30004","20005"],["30005","20006"]]);
  const review = module.lessons.find(l => l.review_reason);
  expect(review.rasp_row_ids).toEqual(["20007","20008"]);
  const login = "e2e.edu." + randomUUID().slice(0, 12);
  const password = randomBytes(20).toString("base64url");
  const accountResponse = await page.request.post("/api/admin/accounts", { data: {
    login, password, display_name: "Проверка Edu",
    expires_on: new Date(Date.now() + 86400000*14).toISOString().slice(0,10),
    module_id: module.id
  } });
  expect(accountResponse.status()).toBe(201);
  const account = await accountResponse.json();
  const teacher = await playwright.request.newContext({ baseURL });
  try {
    await loginAPI(teacher, login, password);
    const schedule = await (await teacher.get("/api/schedule?selected_date=2026-12-15&view=month&mode=all")).json();
    expect(schedule.lessons.length).toBe(3);
    expect(schedule.lessons.every(l=>l.module_id===module.id)).toBe(true);
    expect((await teacher.get("/api/lessons/L1/journal")).status()).toBe(404);
    for (const lesson of resolved) {
      const result = await (await teacher.get("/api/lessons/" + lesson.id + "/journal")).json();
      expect(result.status).toBe("ok");
      expect(result.rasp_row_id).toBe(lesson.rasp_row_id);
      expect(result.data.students.every(student=>student.group_id===lesson.group_external_id)).toBe(true);
    }
    const limitedLogin = "e2e.edu." + randomUUID().slice(0, 12);
    const limitedPassword = randomBytes(20).toString("base64url");
    const restricted = await page.request.post("/api/admin/accounts", { data: {
      login: limitedLogin, password: limitedPassword, display_name: "Проверка группы Edu",
      expires_on: new Date(Date.now() + 86400000*14).toISOString().slice(0,10),
      module_id: module.id, group_ids: [resolved[0].group_id],
    } });
    expect(restricted.status()).toBe(201);
    const limitedAccount = await restricted.json();
    const limited = await playwright.request.newContext({ baseURL });
    try {
      await loginAPI(limited, limitedLogin, limitedPassword);
      const ownLesson = await (await limited.get("/api/lessons/" + resolved[0].id)).json();
      expect(ownLesson.rasp_row_ids).toEqual([resolved[0].rasp_row_id]);
      expect((await limited.get("/api/lessons/" + resolved[1].id + "/journal")).status()).toBe(404);
    } finally {
      await limited.dispose();
      await page.request.post("/api/admin/accounts/" + limitedAccount.id + "/revoke");
      if (process.env.EDU_BUFFER_TEST_DATABASE_URL) execFileSync(process.env.EDU_BUFFER_PSQL || "psql", [
        process.env.EDU_BUFFER_TEST_DATABASE_URL, "-v","ON_ERROR_STOP=1","-c",
        "DELETE FROM accounts WHERE id = '" + limitedAccount.id + "'::uuid"
      ], { stdio: "pipe" });
    }
    const ambiguous = await (await teacher.get("/api/lessons/" + review.id + "/journal")).json();
    expect(ambiguous.status).toBe("review");
    expect(ambiguous.data).toBeNull();
    await openJournal(page, review);
    await expect(page.getByText("Требуется сверка журнала", { exact: true })).toBeVisible();
    await expect(page.locator("[data-student-id]")).toHaveCount(0);
    await page.screenshot({ path: artifacts + "/review-1440.png", fullPage: true, animations: "disabled" });
  } finally {
    await teacher.dispose();
    await page.request.post("/api/admin/accounts/" + account.id + "/revoke");
    if (process.env.EDU_BUFFER_TEST_DATABASE_URL) execFileSync(process.env.EDU_BUFFER_PSQL || "psql", [
      process.env.EDU_BUFFER_TEST_DATABASE_URL, "-v","ON_ERROR_STOP=1","-c",
      "DELETE FROM accounts WHERE id = '" + account.id + "'::uuid"
    ], { stdio: "pipe" });
  }
});

test("Итерация 2 · пустой месяц и неделя на стыке месяцев", async ({ page }) => {
  await loginUI(page,"teacher.demo");
  await page.goto("/schedule?date=2026-11-30&view=week");
  await expect(page.getByTestId("calendar-week")).toBeVisible();
  const state = await (await page.request.get("/api/schedule?selected_date=2026-11-30&view=week")).json();
  expect(state.source_states.map(s=>s.period).sort()).toEqual(["2026-11-01","2026-12-01"]);
  expect(state.source_states.every(s=>s.status==="ok" && s.last_success_at)).toBe(true);
  expect(state.lessons).toEqual([]);
  await page.goto("/schedule?date=2026-12-15&view=list");
  await expect(page.locator("[data-lesson-id]")).toHaveCount(2);
  await page.goto("/schedule?date=2026-11-15&view=list");
  await expect(page.getByText("На эту дату нет занятий")).toBeVisible();
  await expect(page.getByText("Обновлено", { exact: true })).toBeVisible();
});

test("Итерация 2 · сохранённая выдача при ошибке отображается в интерфейсе", async ({ page }) => {
  await loginUI(page, "teacher.demo");
  // Inject the same structured error state produced by the persistence test;
  // cached lessons and timestamp remain untouched in this UI-only scenario.
  await page.route("**/api/schedule?**", async route => {
    const response = await route.fetch();
    const data = await response.json();
    data.source_states = data.source_states.map(state => ({ ...state, status: "error", error_code: "network", error_message: "Источник Edu недоступен." }));
    await route.fulfill({ response, json: data });
  });
  await page.goto("/schedule?date=2026-12-15&view=list");
  await expect(page.getByText("Ошибка обновления", { exact: true })).toBeVisible();
  await expect(page.getByText(/Показаны сохранённые данные/)).toBeVisible();
  await expect(page.getByText(/Последнее успешное чтение/)).toBeVisible();
  await expect(page.locator("[data-lesson-id]")).toHaveCount(2);
});

test("Итерация 2 · журнал на 360, 390, 768 и 1440 px", async ({ page }) => {
  await loginUI(page,"teacher.demo");
  for (const width of [360,390,768,1440]) {
    await page.setViewportSize({ width, height: width===1440?1050:900 });
    await page.goto("/lessons/L1/journal");
    await expect(page.locator("[data-student-id]")).toHaveCount(3);
    await expect.poll(() => page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
    if (width===390 || width===1440) await page.screenshot({path: artifacts + "/journal-" + width + ".png", fullPage: true, animations: "disabled"});
  }
});
