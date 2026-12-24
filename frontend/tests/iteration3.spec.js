import { test as base, expect } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { randomBytes, randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

const credentials = JSON.parse(readFileSync(process.env.EDU_BUFFER_CREDENTIALS || "../.local/demo-credentials.json", "utf8"));
const artifacts = resolve(process.env.EDU_BUFFER_ITERATION3_ARTIFACTS || "../artifacts/iteration-3");
mkdirSync(artifacts, { recursive: true });

async function login(page, username, password = credentials[username]) {
  await page.goto("/login");
  await page.getByLabel("Логин", { exact: true }).fill(username);
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Войти в личный кабинет" }).click();
  await expect(page).not.toHaveURL(/\/login$/);
}

const test = base.extend({
  pilot: async ({ browser, page }, use) => {
    const context = await browser.newContext({ baseURL: base.info().project.use.baseURL });
    const responsible = await context.newPage();
    const suffix = randomUUID().slice(0, 8);
    const username = "e2e.work." + suffix;
    const password = randomBytes(20).toString("base64url");
    const author = "Тест преподавателя " + suffix;
    let account;
    try {
      await login(responsible, "responsible.demo");
      const response = await responsible.request.post("/api/admin/accounts", { data: {
        login: username, password, display_name: author, module_id: "M1",
        expires_on: new Date(Date.now() + 14 * 86400000).toISOString().slice(0, 10)
      } });
      expect(response.status()).toBe(201);
      account = await response.json();
      await login(page, username, password);
      await use({ teacher: page, responsible, author, username, password });
    } finally {
      if (account) {
        await responsible.request.post("/api/admin/accounts/" + account.id + "/revoke");
        if (process.env.EDU_BUFFER_TEST_DATABASE_URL) {
          execFileSync(process.env.EDU_BUFFER_PSQL || "psql", [
            process.env.EDU_BUFFER_TEST_DATABASE_URL, "-v", "ON_ERROR_STOP=1", "-c",
            "BEGIN; DELETE FROM work_versions WHERE author_id='" + account.id + "'::uuid;" +
            "DELETE FROM work_drafts WHERE owner_id='" + account.id + "'::uuid;" +
            "DELETE FROM move_requests WHERE author_id='" + account.id + "'::uuid;" +
            "DELETE FROM accounts WHERE id='" + account.id + "'::uuid; COMMIT;"
          ], { stdio: "pipe" });
        }
      }
      await context.close();
    }
  }
});
test.setTimeout(90000);

const save = page => page.getByRole("button", { name: "Сохранить черновик", exact: true }).click();
const submit = page => page.getByRole("button", { name: /^(Сохранить и передать|Передать ответственному)$/ }).click();
const topic = (page, number) => page.getByLabel("Тема " + number, { exact: true });
const draft = async (page, kind, id) => (await page.request.get("/api/work/drafts/" + kind + "/" + id)).json();
async function openReceived(responsible, author, kind, version) {
  await responsible.goto("/received");
  const row = responsible.locator(".received-row").filter({ hasText: author }).filter({ hasText: kind });
  await expect(row).toHaveCount(1);
  await expect(row.getByText("v" + version, { exact: true })).toBeVisible();
  await row.click();
  await expect(responsible.getByText("Передано · v" + version, { exact: true })).toBeVisible();
}
async function width(page, pixels) {
  await page.setViewportSize({ width: pixels, height: 960 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(pixels);
}
async function screen(page, name) {
  await page.screenshot({ path: artifacts + "/" + name + ".png", fullPage: true, animations: "disabled" });
}

test("AC-03 · темплан, передача, сбой и неизменяемость версий; AC-10 · конфликт", async ({ pilot }) => {
  const { teacher, responsible, author } = pilot;
  await teacher.goto("/modules/M1");
  await expect(teacher.locator(".plan-row")).toHaveCount(3);
  await topic(teacher, 2).fill("");
  const accordion = teacher.getByRole("button", { name: /Тематический план/ });
  await accordion.click();
  await accordion.click();
  await expect(topic(teacher, 2)).toHaveValue("");
  teacher.once("dialog", dialog => dialog.dismiss());
  await teacher.getByRole("link", { name: "К модулям", exact: true }).click();
  await expect(topic(teacher, 2)).toHaveValue("");
  await save(teacher);
  await expect(teacher.getByText("Черновик сохранён · ревизия 1", { exact: true })).toBeVisible();
  await teacher.reload();
  await expect(topic(teacher, 2)).toHaveValue("");
  await submit(teacher);
  await expect(teacher.getByRole("alert").filter({ hasText: "Не заполнено строк: 1" })).toBeVisible();
  await expect(topic(teacher, 2)).toBeFocused();
  await screen(teacher, "plan-validation-1440");
  await topic(teacher, 2).fill("Локальная тема v1");
  await submit(teacher);
  await expect(teacher.getByText("Передано ответственному · v1", { exact: true }).first()).toBeVisible();
  await openReceived(responsible, author, "Тематический план", 1);
  await expect(responsible.locator("[data-received-row='P2']")).toContainText("Локальная тема v1");
  const firstURL = responsible.url();

  await topic(teacher, 2).fill("Локальная тема v2");
  await save(teacher);
  await expect(teacher.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  await openReceived(responsible, author, "Тематический план", 1);
  await expect(responsible.locator("[data-received-row='P2']")).toContainText("Локальная тема v1");
  await teacher.getByRole("button", { name: "Передать ответственному", exact: true }).dblclick();
  await expect(teacher.getByText("Передано ответственному · v2", { exact: true }).first()).toBeVisible();
  const current = await draft(teacher, "plan", "M1");
  const body = { revision: current.revision, source_token: current.source_token,
    rows: current.rows.map(({ row_id, topic, description }) => ({ row_id, topic, description })) };
  const repeats = await Promise.all([1, 2].map(() => teacher.request.post("/api/work/drafts/plan/M1/submit", { data: body })));
  for (const reply of repeats) {
    expect(reply.status()).toBe(200);
    expect((await reply.json()).latest_version.version).toBe(2);
  }
  await openReceived(responsible, author, "Тематический план", 2);
  await expect(responsible.locator("[data-received-row='P2']")).toContainText("Локальная тема v2");
  await responsible.goto(firstURL);
  await expect(responsible.locator("[data-received-row='P2']")).toContainText("Локальная тема v1");

  await topic(teacher, 2).fill("Неудачная передача");
  await teacher.route("**/api/work/drafts/plan/M1/submit", route => route.fulfill({
    status: 503, contentType: "application/json", body: JSON.stringify({ detail: "Тестовый сбой передачи" })
  }));
  await submit(teacher);
  await expect(teacher.getByRole("alert").filter({ hasText: "Тестовый сбой передачи" })).toBeVisible();
  await expect(topic(teacher, 2)).toHaveValue("Неудачная передача");
  await openReceived(responsible, author, "Тематический план", 2);
  await teacher.unroute("**/api/work/drafts/plan/M1/submit");
  await save(teacher);
  await expect(teacher.getByText(/Черновик сохранён · ревизия/)).toBeVisible();

  const secondTab = await teacher.context().newPage();
  await secondTab.goto("/modules/M1");
  await expect(topic(secondTab, 2)).toHaveValue("Неудачная передача");
  await topic(teacher, 2).fill("Первая вкладка");
  await save(teacher);
  await expect(teacher.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  await topic(secondTab, 2).fill("Вторая вкладка");
  await save(secondTab);
  await expect(secondTab.getByRole("alert").filter({ hasText: "Черновик был изменён" })).toBeVisible();
  await expect(secondTab.getByRole("alert")).toContainText("Первая вкладка");
  await expect(secondTab.getByRole("alert")).toContainText("Вторая вкладка");
  expect((await draft(teacher, "plan", "M1")).rows[1].topic).toBe("Первая вкладка");
  await screen(secondTab, "plan-conflict-1440");
  await secondTab.getByRole("button", { name: "Сверить и оставить мой ввод" }).click();
  await expect(topic(secondTab, 2)).toHaveValue("Вторая вкладка");
  await save(secondTab);
  await expect(secondTab.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  expect((await draft(teacher, "plan", "M1")).rows[1].topic).toBe("Вторая вкладка");
  await secondTab.close();
  await teacher.reload();
  await expect(topic(teacher, 2)).toHaveValue("Вторая вкладка");
  for (const pixels of [360,390,768,1440]) await width(teacher, pixels);
  await screen(teacher, "plan-1440");
});

test("Excel · официальный шаблон, предпросмотр, ошибки и подтверждение", async ({ pilot }) => {
  const { teacher } = pilot;
  await teacher.goto("/modules/M1");
  await expect(teacher.locator(".plan-row")).toHaveCount(3);
  const initial = await draft(teacher, "plan", "M1");
  const row = initial.rows[0];
  function workbook(invalid) {
    const data = JSON.stringify({ row, invalid });
    return execFileSync(resolve("../.venv/bin/python"), ["-c",
      "import sys,json,io; from openpyxl import Workbook; d=json.loads(sys.argv[1]); r=d['row']; w=Workbook(); s=w.active; s.append(['№','Дисциплина','Тема','Тип встречи','Продолжительность, часов','Преподаватель','Описание']); s.append([r['position'],r['discipline'],'Тема из Excel',r['meeting_type'],r['hours'],'Чужой преподаватель' if d['invalid'] else r['teacher_name'],'Описание из Excel']); f=io.BytesIO(); w.save(f); sys.stdout.buffer.write(f.getvalue())",
      data]);
  }
  const upload = teacher.getByLabel("Файл тематического плана");
  const inspect = async invalid => {
    await upload.setInputFiles({ name: "templan.xlsx", mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer: workbook(invalid) });
    await teacher.getByRole("button", { name: "Предпросмотр", exact: true }).click();
  };
  await inspect(true);
  await expect(teacher.getByRole("alert")).toContainText("Строка 2");
  await expect(teacher.getByRole("button", { name: "Применить в черновик" })).toBeDisabled();
  await teacher.getByRole("button", { name: "Отменить предпросмотр" }).click();
  await inspect(false);
  await expect(teacher.locator(".preview-change")).toContainText("Тема из Excel");
  await expect(topic(teacher, 1)).toHaveValue(row.topic);
  expect((await draft(teacher, "plan", "M1")).revision).toBe(initial.revision);
  for (const pixels of [360,390,768,1440]) await width(teacher, pixels);
  await screen(teacher, "excel-preview-1440");
  await teacher.getByRole("button", { name: "Отменить предпросмотр" }).click();
  await teacher.reload();
  await expect(topic(teacher, 1)).toHaveValue(row.topic);
  await inspect(false);
  await expect(teacher.getByRole("button", { name: "Применить в черновик" })).toBeEnabled();
  await teacher.getByRole("button", { name: "Применить в черновик" }).click();
  await expect(teacher.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  await teacher.reload();
  await expect(topic(teacher, 1)).toHaveValue("Тема из Excel");
  await expect(teacher.getByLabel("Описание 1", { exact: true })).toHaveValue("Описание из Excel");
});

test("AC-04 · заявка, согласование, решение в карточке и отказ", async ({ pilot }) => {
  const { teacher, responsible, author } = pilot;
  await teacher.goto("/schedule?date=2026-12-15&view=list&lesson=L1");
  await teacher.getByRole("link", { name: "Запросить перенос" }).click();
  const send = teacher.getByRole("button", { name: "Отправить заявку" });
  await send.click();
  await expect(teacher.getByRole("alert")).toContainText("причину");
  await teacher.getByLabel("Причина переноса").fill("Занята аудитория");
  await send.click();
  await expect(teacher.getByRole("alert")).toContainText("Измените дату");
  await teacher.getByLabel("Новая дата").fill("2026-12-17");
  await teacher.getByLabel("Начало", { exact: true }).fill("14:15");
  await teacher.getByLabel("Окончание", { exact: true }).fill("15:45");
  await send.click();
  await expect(teacher.getByText("На рассмотрении", { exact: true })).toBeVisible();
  await teacher.reload();
  await expect(teacher.getByText("На рассмотрении", { exact: true })).toBeVisible();
  await responsible.goto("/requests");
  const card = responsible.locator(".move-card").filter({ hasText: author }).first();
  await expect(card).toContainText("Исходное занятие");
  await expect(card).toContainText("Предложенный перенос");
  await expect(card).toContainText("14:15–15:45");
  for (const pixels of [360,390,768,1440]) await width(responsible, pixels);
  await screen(responsible, "move-review-1440");
  await card.getByLabel("Комментарий ответственного").fill("Аудитория свободна");
  await card.getByRole("button", { name: "Согласовать" }).click();
  await expect(card.getByText("Согласовано", { exact: true })).toBeVisible();
  await teacher.goto("/schedule?date=2026-12-15&view=list&lesson=L1");
  await expect(teacher.getByRole("dialog")).toContainText("Аудитория свободна");
  expect((await (await teacher.request.get("/api/lessons/L1")).json()).date).toBe("2026-12-15");
  await teacher.getByRole("link", { name: "Открыть заявку" }).click();
  await expect(teacher.getByText("Согласовано", { exact: true })).toBeVisible();
  for (const pixels of [360,390,768,1440]) await width(teacher, pixels);

  await teacher.goto("/lessons/L2/move");
  await teacher.getByLabel("Аудитория", { exact: true }).fill("Тест 208");
  await teacher.getByLabel("Причина переноса").fill("Проверка отказа");
  await send.click();
  await expect(teacher.getByText("На рассмотрении", { exact: true })).toBeVisible();
  await responsible.reload();
  const pending = responsible.locator(".move-card").filter({ hasText: "Проверка отказа" });
  await pending.getByLabel("Комментарий ответственного").fill("Нет свободного помещения");
  await pending.getByRole("button", { name: "Отклонить" }).click();
  await expect(pending.getByText("Отклонено", { exact: true })).toBeVisible();
  await teacher.reload();
  await expect(teacher.getByText("Нет свободного помещения", { exact: true })).toBeVisible();
});

test("AC-05 · неполный черновик, ведомость v2, группы и изоляция", async ({ pilot }) => {
  const { teacher, responsible, author } = pilot;
  await teacher.goto("/schedule?date=2026-12-15&view=list&lesson=L1");
  await teacher.getByRole("link", { name: "Посещаемость" }).click();
  await expect(teacher.locator("[data-work-row]")).toHaveCount(3);
  await expect(teacher.getByRole("button", { name: "Не отмечено", exact: true, pressed: true })).toHaveCount(3);
  const mark = (id, name) => teacher.locator("[data-work-row='" + id + "']").getByRole("button", { name, exact: true });
  await mark("60001", "Присутствовал").click();
  await mark("60002", "Отсутствовал").click();
  await save(teacher);
  await expect(teacher.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  await teacher.reload();
  await expect(mark("60001", "Присутствовал")).toHaveAttribute("aria-pressed", "true");
  await expect(mark("60002", "Отсутствовал")).toHaveAttribute("aria-pressed", "true");
  await submit(teacher);
  await expect(teacher.getByRole("alert")).toContainText("Не заполнено строк: 1");
  await expect(teacher.locator("[data-work-row='60003']")).toHaveClass(/invalid-row/);
  await expect(mark("60003", "Не отмечено")).toBeFocused();
  await mark("60003", "Присутствовал").click();
  await submit(teacher);
  await expect(teacher.getByText("Передано ответственному · v1", { exact: true }).first()).toBeVisible();
  await mark("60002", "Присутствовал").click();
  await submit(teacher);
  await expect(teacher.getByText("Передано ответственному · v2", { exact: true }).first()).toBeVisible();
  await openReceived(responsible, author, "Посещаемость", 2);
  await expect(responsible.locator("[data-received-row='60002']")).toContainText("Присутствовал");
  await expect(responsible.locator("[data-received-row]")).toHaveCount(3);
  for (const pixels of [360,390,768,1440]) await width(responsible, pixels);
  await screen(responsible, "received-attendance-1440");
  expect((await responsible.request.get("/api/work/drafts/attendance/L1")).status()).toBe(403);
  expect((await teacher.request.get("/api/work/received")).status()).toBe(403);
  expect((await teacher.request.get("/api/work/drafts/plan/M2")).status()).toBe(404);
  expect((await teacher.request.get("/api/work/drafts/attendance/L4")).status()).toBe(404);
  expect((await teacher.request.get("/api/work/lessons/L4/move")).status()).toBe(404);
  const own = await (await teacher.request.get("/api/work/lessons/L1/move")).json();
  expect((await teacher.request.post("/api/work/lessons/L4/move", { data: { date: "2026-12-17", start_time: "14:15", end_time: "15:45", room: "Тест", reason: "Проверка", original: own.source } })).status()).toBe(404);
  for (const pixels of [360,390,768,1440]) {
    await width(teacher, pixels);
    if (pixels === 390 || pixels === 1440) await screen(teacher, "attendance-" + pixels);
  }
  await teacher.goto("/lessons/L2/attendance");
  await expect(teacher.locator("[data-work-row]")).toHaveCount(2);
  await expect(teacher.getByRole("button", { name: "Не отмечено", exact: true, pressed: true })).toHaveCount(2);
  await expect(teacher.locator("[data-work-row='60001']")).toHaveCount(0);
});

test("SECURITY · вредный текст темплана отображается без выполнения JavaScript", async ({ pilot }) => {
  const { teacher, responsible, author } = pilot;
  const payload = '<script>window.eduBufferXss = true</script><img src=x onerror="window.eduBufferXss = true">';
  await teacher.goto("/modules/M1");
  await topic(teacher, 1).fill(payload);
  await save(teacher);
  await teacher.reload();
  await expect(topic(teacher, 1)).toHaveValue(payload);
  await submit(teacher);
  await expect(teacher.getByText("Передано ответственному · v1", { exact: true }).first()).toBeVisible();
  await openReceived(responsible, author, "Тематический план", 1);
  const received = responsible.locator("[data-received-row='P1']");
  await expect(received).toContainText(payload);
  await expect(received.locator("script, img")).toHaveCount(0);
  expect(await responsible.evaluate(() => window.eduBufferXss)).toBeUndefined();
  expect(await teacher.evaluate(() => window.eduBufferXss)).toBeUndefined();
});
