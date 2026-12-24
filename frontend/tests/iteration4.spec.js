import { test as base, expect } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { randomBytes, randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

const credentials = JSON.parse(readFileSync(process.env.EDU_BUFFER_CREDENTIALS || "../.local/demo-credentials.json", "utf8"));
const artifacts = resolve(process.env.EDU_BUFFER_ITERATION4_ARTIFACTS || "../artifacts/iteration-4");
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
    const username = "e2e.material." + suffix;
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
            "BEGIN; DELETE FROM grade_history WHERE event_id IN (SELECT id FROM materials WHERE owner_id='" + account.id + "'::uuid);" +
            "DELETE FROM grade_entries WHERE event_id IN (SELECT id FROM materials WHERE owner_id='" + account.id + "'::uuid);" +
            "DELETE FROM material_versions WHERE material_id IN (SELECT id FROM materials WHERE owner_id='" + account.id + "'::uuid);" +
            "DELETE FROM materials WHERE owner_id='" + account.id + "'::uuid;" +
            "DELETE FROM work_versions WHERE author_id='" + account.id + "'::uuid;" +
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

const pdf = execFileSync(resolve("../.venv/bin/python"), ["-c", "import sys; sys.path.insert(0,'../backend/tests'); from test_materials import pdf_document; sys.stdout.buffer.write(pdf_document())"]);
const modulePath="/modules/M1/materials/";
const materialAPI="/api/materials/modules/M1";
const button=(page,name)=>page.getByRole("button",{name,exact:true});
async function width(page,pixels){
  await page.setViewportSize({width:pixels,height:960});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(pixels);
}
async function screen(page,name){await page.evaluate(()=>window.scrollTo(0,0));await page.screenshot({path:artifacts+"/"+name+".png",fullPage:true,animations:"disabled"});}
async function addDocument(teacher){
  await teacher.goto(modulePath+"documents");
  await button(teacher,"Добавить документ").click();
  await teacher.getByLabel("Название",{exact:true}).fill("Материалы модуля");
  await teacher.getByLabel("Тип документа").selectOption("Силлабус");
  await teacher.getByLabel("Файл PDF или DOCX").setInputFiles({name:"materials.pdf",mimeType:"application/pdf",buffer:pdf});
  await button(teacher,"Сохранить документ").click();
  await expect(teacher.getByRole("heading",{name:"Материалы модуля",exact:true})).toBeVisible();
  return (await (await teacher.request.get(materialAPI)).json()).documents[0];
}

test("AC-06 · документы, повреждённая замена, силлабус и сверка",async({pilot,browser})=>{
  const {teacher,responsible,author}=pilot;
  const doc=await addDocument(teacher);
  const url="/api/materials/files/"+doc.latest_version.id;
  expect((await (await teacher.request.get(url)).body()).equals(pdf)).toBe(true);
  await button(teacher,"Заменить").click();
  await teacher.getByLabel("Файл PDF или DOCX").setInputFiles({name:"broken.pdf",mimeType:"application/pdf",buffer:Buffer.from("%PDF-1.4\nbroken\n%%EOF")});
  await button(teacher,"Сохранить документ").click();
  await expect(teacher.getByRole("alert")).toContainText("повреждён");
  expect((await (await teacher.request.get(url)).body()).equals(pdf)).toBe(true);
  await button(teacher,"Отмена").click();
  await button(teacher,"Заменить").click();
  await teacher.getByLabel("Файл PDF или DOCX").setInputFiles({name:"materials-v2.pdf",mimeType:"application/pdf",buffer:pdf});
  await button(teacher,"Сохранить документ").click();
  await expect(teacher.getByText("v2",{exact:true})).toBeVisible();
  await button(teacher,"История версий").click();
  await expect(teacher.getByText("Версия 1",{exact:true})).toBeVisible();
  await screen(teacher,"documents-1440");
  await teacher.getByRole("link",{name:"Силлабус",exact:true}).click();
  await teacher.getByLabel("Цели",{exact:true}).fill("Подготовить проект");
  await teacher.getByLabel("Результаты обучения").fill("Демонстрация прототипа");
  await teacher.getByLabel("Порядок работы").fill("Практические занятия");
  await teacher.getByLabel("Порядок оценивания").fill("Защита проекта");
  await teacher.getByLabel("Документ",{exact:true}).selectOption(doc.id);
  await button(teacher,"Сохранить черновик").click();
  await expect(teacher.getByRole("status")).toContainText("Черновик");
  await button(teacher,"Передать силлабус").click();
  await expect(teacher.getByText("Передано · v1",{exact:true})).toBeVisible();
  await screen(teacher,"syllabus-1440");
  for(const pixels of [360,390,768,1440])await width(teacher,pixels);
  await responsible.goto("/received-materials");
  const syllabus=responsible.locator(".received-row").filter({hasText:author}).filter({hasText:"Силлабус"});
  await expect(syllabus).toHaveCount(1);
  await syllabus.click();
  await expect(responsible.getByText("Подготовить проект",{exact:true})).toBeVisible();
  const oldURL=responsible.url();
  await teacher.goto("/modules/M1");
  await teacher.getByLabel("Тема 1",{exact:true}).fill("Изменённая тема");
  await button(teacher,"Сохранить черновик").click();
  await expect(teacher.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  await teacher.goto(modulePath+"syllabus");
  await expect(teacher.getByText(/Требуется сверка/)).toBeVisible();
  await expect(button(teacher,"Передать силлабус")).toBeDisabled();
  await screen(teacher,"syllabus-review-1440");
  await responsible.reload();
  await expect(responsible.getByText("1. Постановка задачи",{exact:true})).toBeVisible();
  await teacher.getByLabel("Я сверил связанные версии").check();
  await button(teacher,"Передать силлабус").click();
  await expect(teacher.getByText("Передано · v2",{exact:true})).toBeVisible();
  await responsible.goto(oldURL);
  await expect(responsible.getByText("1. Постановка задачи",{exact:true})).toBeVisible();
  const other=await browser.newContext({baseURL:base.info().project.use.baseURL});
  try{
    const p=await other.newPage();await login(p,"teacher.other");
    expect((await p.request.get(url)).status()).toBe(404);
    expect((await p.request.get("/api/materials/documents/"+doc.id+"/versions")).status()).toBe(404);
  }finally{await other.close();}
});

async function createEvent(teacher,checkInvalid=false){
  await teacher.goto(modulePath+"events");
  await button(teacher,"Создать КМ").click();
  await teacher.getByLabel("Название КМ").fill("Защита проекта");
  await teacher.getByLabel("ИКС-1",{exact:true}).check();
  await teacher.getByLabel("Начало (МСК)").fill("2026-12-15T12:00");
  await teacher.getByLabel("Срок сдачи (МСК)").fill(checkInvalid?"2026-12-14T12:00":"2026-12-17T14:00");
  await teacher.getByLabel("Максимальный балл").fill("10");
  await teacher.getByLabel("Критерий 1",{exact:true}).fill("Проект");
  await teacher.getByLabel("Вес 1",{exact:true}).fill("6");
  await button(teacher,"Добавить критерий").click();
  await teacher.getByLabel("Критерий 2",{exact:true}).fill("Защита");
  await teacher.getByLabel("Вес 2",{exact:true}).fill(checkInvalid?"5":"4");
  if(checkInvalid){
    await button(teacher,"Опубликовать КМ").click();
    await expect(teacher.getByRole("alert")).toContainText("позже начала");
    await teacher.getByLabel("Срок сдачи (МСК)").fill("2026-12-17T14:00");
    await button(teacher,"Опубликовать КМ").click();
    await expect(teacher.getByRole("alert")).toContainText("Сумма");
    await teacher.getByLabel("Вес 2",{exact:true}).fill("4");
  }
  await button(teacher,"Опубликовать КМ").click();
  await expect(teacher.getByText("Опубликовано · v1",{exact:true})).toBeVisible();
  return (await (await teacher.request.get(materialAPI)).json()).events[0];
}
test("AC-07 · даты, веса, публикация, группа и новая версия КМ",async({pilot})=>{
  const {teacher}=pilot;
  const item=await createEvent(teacher,true);
  await button(teacher,"Редактировать КМ").click();
  await teacher.getByLabel("Срок сдачи (МСК)").fill("2026-12-18T14:00");
  await screen(teacher,"event-1440");
  await button(teacher,"Сохранить КМ").click();
  await expect(teacher.getByText("Опубликовано · v2",{exact:true})).toBeVisible();
  await button(teacher,"История КМ").click();
  await expect(teacher.getByText("v1 · Защита проекта",{exact:true})).toBeVisible();
  await expect(teacher.getByRole("link",{name:"Журнал · ИКС-1"})).toBeVisible();
  await expect(teacher.getByRole("link",{name:"Журнал · ИКС-2"})).toHaveCount(0);
  expect((await teacher.request.get("/api/materials/events/"+item.id+"/groups/G2")).status()).toBe(404);
});

test("AC-08, AC-10 · баллы, исправление, история, ноль и изоляция",async({pilot,browser})=>{
  const {teacher,responsible,author}=pilot;
  const item=await createEvent(teacher);
  await teacher.getByRole("link",{name:"Журнал · ИКС-1"}).click();
  await expect(teacher.locator("[data-grade-student]")).toHaveCount(3);
  const anna=teacher.locator("[data-grade-student='60001']");
  const ilya=teacher.locator("[data-grade-student='60002']");
  const eva=teacher.locator("[data-grade-student='60003']");
  await anna.getByRole("spinbutton").nth(0).fill("5");await anna.getByRole("spinbutton").nth(1).fill("3");
  await anna.getByRole("button",{name:"Сохранить оценку"}).click();
  await expect(anna.getByText("Сохранено: 8 / 10",{exact:true})).toBeVisible();
  await anna.getByRole("spinbutton").nth(0).fill("6");
  await anna.getByRole("button",{name:"Сохранить оценку"}).click();
  await expect(anna.getByRole("alert")).toContainText("причину");
  await anna.getByLabel("Причина исправления").fill("Проверка проекта");
  await anna.getByRole("button",{name:"Сохранить оценку"}).click();
  await expect(anna.getByText("Сохранено: 9 / 10",{exact:true})).toBeVisible();
  await anna.getByRole("button",{name:"История оценок"}).click();
  await expect(anna.getByText("8 → 9",{exact:true})).toBeVisible();
  await anna.getByRole("spinbutton").nth(0).fill("7");
  await anna.getByLabel("Причина исправления").fill("Тест ограничения");
  await anna.getByRole("button",{name:"Сохранить оценку"}).click();
  await expect(anna.getByRole("alert")).toContainText("Проверьте баллы");
  await anna.getByRole("spinbutton").nth(0).fill("6");
  await ilya.getByRole("spinbutton").nth(0).fill("0");await ilya.getByRole("spinbutton").nth(1).fill("0");
  await ilya.getByRole("button",{name:"Сохранить оценку"}).click();
  await expect(ilya.getByText("Сохранено: 0 / 10",{exact:true})).toBeVisible();
  await expect(eva.getByText("Сохранено: — / 10",{exact:true})).toBeVisible();
  for(const pixels of [360,390,768,1440]){
    await width(teacher,pixels);
    if(pixels===390||pixels===1440)await screen(teacher,"grades-"+pixels);
  }
  await responsible.goto("/received-materials");
  const event=responsible.locator(".received-row").filter({hasText:author}).filter({hasText:"Защита проекта"});
  await event.click();
  await responsible.getByRole("link",{name:"Журнал · ИКС-1"}).click();
  await expect(responsible.locator("[data-grade-student='60001']")).toContainText("Сохранено: 9 / 10");
  await expect(responsible.getByRole("button",{name:"Сохранить оценку"})).toHaveCount(0);
  await teacher.goto(modulePath+"events");
  await button(teacher,"Редактировать КМ").click();
  await teacher.getByLabel("Вес 1",{exact:true}).fill("5");
  await teacher.getByLabel("Вес 2",{exact:true}).fill("5");
  await button(teacher,"Сохранить КМ").click();
  await expect(teacher.getByRole("alert")).toContainText("защищены");
  await button(teacher,"Отмена").click();
  const other=await browser.newContext({baseURL:base.info().project.use.baseURL});
  try{
    const p=await other.newPage();await login(p,"teacher.other");
    const path="/api/materials/events/"+item.id+"/groups/G1";
    expect((await p.request.get(path)).status()).toBe(404);
    expect((await p.request.get(path+"/students/60001/history")).status()).toBe(404);
    expect((await p.request.put(path+"/students/60001",{data:{revision:2,event_revision:1,scores:[6,3],reason:"test"}})).status()).toBe(404);
  }finally{await other.close();}
});
