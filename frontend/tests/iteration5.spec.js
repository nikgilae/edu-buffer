import { test as base, expect } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import { createHash, randomBytes, randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

const credentials = JSON.parse(readFileSync(process.env.EDU_BUFFER_CREDENTIALS || "../.local/demo-credentials.json", "utf8"));
const artifacts = resolve(process.env.EDU_BUFFER_ITERATION5_ARTIFACTS || "../artifacts/iteration-5");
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
    const username = "e2e.transfer." + suffix;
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
            "BEGIN; DELETE FROM transfer_audit WHERE account_id='" + account.id + "'::uuid;" +
            "DELETE FROM transfer_rows WHERE job_id IN (SELECT id FROM transfer_jobs WHERE account_id='" + account.id + "'::uuid);" +
            "DELETE FROM transfer_jobs WHERE account_id='" + account.id + "'::uuid;" +
            "DELETE FROM simulated_values WHERE account_id='" + account.id + "'::uuid;" +
            "DELETE FROM transfer_profiles WHERE account_id='" + account.id + "'::uuid;" +
            "DELETE FROM grade_history WHERE event_id IN (SELECT id FROM materials WHERE owner_id='" + account.id + "'::uuid);" +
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

const pdf=execFileSync(resolve("../.venv/bin/python"),["-c","import sys; sys.path.insert(0,'../backend/tests'); from test_materials import pdf_document; sys.stdout.buffer.write(pdf_document())"]);
const button=(scope,name)=>scope.getByRole("button",{name,exact:true});
const card=(page,kind)=>page.locator("[data-transfer-kind='"+kind+"']");
const line=(scope,key)=>scope.locator("[data-transfer-row='"+key+"']");
async function json(response){expect(response.ok()).toBe(true);return response.json();}
async function screen(page,name){await page.evaluate(()=>window.scrollTo(0,0));await page.screenshot({path:artifacts+"/"+name+".png",fullPage:true,animations:"disabled"});}
async function seedDraft(teacher,kind,id){
  const path="/api/work/drafts/"+kind+"/"+id;
  const data=await json(await teacher.request.get(path));
  const rows=data.rows.map((r,i)=>kind==="plan"?{row_id:r.row_id,topic:"Тема сверки "+(i+1),description:r.description}:{row_id:r.row_id,status:["absent","present","present"][i]});
  await json(await teacher.request.post(path+"/submit",{data:{revision:data.revision,source_token:data.source_token,rows}}));
}
async function openTransfer(pilot){
  const {responsible,username}=pilot;
  await responsible.goto("/transfer");
  await responsible.locator("[data-transfer-account='"+username+"']").click();
  await expect(responsible.getByRole("heading",{name:"Назначение для передачи"})).toBeVisible();
  await expect(responsible.getByText("Назначение доступно",{exact:true})).toBeVisible();
  await expect(responsible.getByLabel("Штатный userID",{exact:true})).toHaveCount(0);
  await expect(responsible.getByLabel("Штатный teacherID",{exact:true})).toHaveCount(0);
  return responsible.url().split("/").at(-1);
}
async function prepare(page,kind){
  const item=card(page,kind);
  await item.getByRole("button",{name:/^Сверить строки/}).click();
  await button(item,"Подтвердить сверку").click();
  await expect(item.locator(".transfer-row")).toHaveCount(await item.locator(".transfer-row").count());
  await expect(item.getByText(/Осталось строк:/)).toBeVisible();
  return item;
}

test("AC-09 · успех, тайм-аут, конфликт, частичное принятие, закрытие доступа",async({pilot})=>{
  const {teacher,responsible}=pilot;
  await seedDraft(teacher,"plan","M1");
  await seedDraft(teacher,"attendance","L1");
  const owner=await openTransfer(pilot);
  expect((await teacher.request.get("/api/transfer/accounts/"+owner)).status()).toBe(403);
  const close=button(responsible,"Завершить переход и закрыть доступ");
  await expect(close).toBeDisabled();
  const plan=await prepare(responsible,"plan");
  await expect(line(plan,"P1")).toBeVisible();
  await button(line(plan,"P1"),"Передать строку").click();
  await expect(line(plan,"P1").getByText("Подтверждено имитатором",{exact:true})).toBeVisible();
  await line(plan,"P2").getByLabel("Режим имитатора P2").selectOption("timeout");
  await button(line(plan,"P2"),"Передать строку").click();
  await expect(line(plan,"P2").getByText("Исход неизвестен",{exact:true})).toBeVisible();
  await screen(responsible,"timeout-1440");
  await responsible.reload();
  await expect(plan.getByText("Осталось строк: 2",{exact:true})).toBeVisible();
  await plan.getByRole("button",{name:/^Сверить строки/}).click();
  await button(line(plan,"P2"),"Проверить результат").click();
  await expect(line(plan,"P2").getByText("Подтверждено имитатором",{exact:true})).toBeVisible();
  await expect(line(plan,"P2")).toContainText("Попыток: 1");
  await line(plan,"P3").getByLabel("Режим имитатора P3").selectOption("conflict");
  await button(line(plan,"P3"),"Передать строку").click();
  await expect(line(plan,"P3").getByText("Конфликт",{exact:true})).toBeVisible();
  await expect(line(plan,"P3")).toContainText("Изменено в имитаторе Edu");
  await button(line(plan,"P3"),"Решение по строке").click();
  await line(plan,"P3").getByLabel("Решение P3").selectOption("accept_source");
  await line(plan,"P3").getByLabel("Основание решения").fill("Ответственный принял внешнюю редакцию");
  await line(plan,"P3").getByLabel("Доказательство проверки в Edu").fill("DEMO-71003");
  await screen(responsible,"conflict-1440");
  await button(line(plan,"P3"),"Зафиксировать решение").click();
  await expect(line(plan,"P3").getByText("Ручное подтверждение",{exact:true})).toBeVisible();
  await expect(line(plan,"P1")).toContainText("Попыток: 1");
  expect((await responsible.request.post("/api/transfer/accounts/"+owner+"/close",{data:{reason:"Проверка запрета"}})).status()).toBe(409);
  const attendance=await prepare(responsible,"attendance");
  await attendance.getByLabel("Режим имитатора Посещаемость",{exact:false}).first().selectOption("partial");
  await button(attendance,"Передать оставшиеся строки").click();
  await expect(line(attendance,"60001").getByText("Подтверждено имитатором",{exact:true})).toBeVisible();
  await expect(attendance.getByText("Ошибка · можно повторить",{exact:true})).toHaveCount(2);
  await screen(responsible,"partial-1440");
  await attendance.getByLabel("Режим имитатора Посещаемость",{exact:false}).first().selectOption("success");
  await button(attendance,"Передать оставшиеся строки").click();
  await expect(attendance.getByText("Подтверждено имитатором",{exact:true})).toHaveCount(3);
  await expect(line(attendance,"60001")).toContainText("Попыток: 1");
  await expect(responsible.getByText("Осталось: 0",{exact:true})).toBeVisible();
  for(const width of [360,390,768,1440]){
    await responsible.setViewportSize({width,height:960});
    expect(await responsible.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    if(width===390)await screen(responsible,"reconciliation-390");
  }
  await button(responsible,"История сверки и передачи").click();
  await expect(responsible.getByText("Доказательство: DEMO-71003",{exact:true})).toBeVisible();
  await responsible.getByLabel("Основание завершения перехода").fill("Репетиция завершена");
  await expect(close).toBeEnabled();
  await close.click();
  await expect(responsible.getByText("Переход завершён",{exact:true})).toBeVisible();
  expect((await teacher.request.get("/api/auth/me")).status()).toBe(401);
  await screen(responsible,"closed-1440");
});

test("FR-13 · КМ перед оценками, ручной документ и силлабус",async({pilot})=>{
  const {teacher,responsible}=pilot;
  const module="/api/materials/modules/M1";
  const doc=await json(await teacher.request.post(module+"/documents",{multipart:{
    title:"Материал для передачи",doc_type:"Силлабус",file:{name:"material.pdf",mimeType:"application/pdf",buffer:pdf}
  }}));
  const event=await json(await teacher.request.post(module+"/events",{data:{revision:0,title:"Тестовое КМ",
    groups:["G1"],start:"2026-12-15T12:00:00+03:00",due:"2026-12-17T14:00:00+03:00",maximum:10,criteria:[{name:"Проект",max:10}],published:true}}));
  await json(await teacher.request.put("/api/materials/events/"+event.id+"/groups/G1/students/60001",{data:{revision:0,event_revision:1,scores:[0],reason:""}}));
  const syllabus={revision:0,goals:"Цели",outcomes:"Результаты",process:"Работа",assessment:"Оценивание",document_id:doc.id};
  const saved=await json(await teacher.request.put(module+"/syllabus",{data:syllabus}));
  await json(await teacher.request.put(module+"/syllabus",{data:{...syllabus,revision:saved.revision,dependency_token:saved.token,submit:true}}));
  const owner=await openTransfer(pilot);
  const grade=await prepare(responsible,"grade");
  await expect(button(grade,"Передать оставшиеся строки")).toBeDisabled();
  const syllabusCard=await prepare(responsible,"syllabus");
  await expect(syllabusCard.getByText(/Сначала завершите передачу связанных версий/)).toBeVisible();
  const eventCard=await prepare(responsible,"event");
  await button(eventCard,"Передать оставшиеся строки").click();
  await expect(eventCard.getByText("Завершено",{exact:true})).toBeVisible();
  await button(grade,"Передать оставшиеся строки").click();
  await expect(grade.getByText("Завершено",{exact:true})).toBeVisible();
  const docCard=await prepare(responsible,"document");
  await expect(docCard.getByText("Требуется ручной перенос",{exact:true})).toBeVisible();
  await button(docCard,"Решение по строке").click();
  await docCard.getByLabel("Основание решения").fill("Репетиция ручного переноса");
  await docCard.getByLabel("Идентификатор документа в Edu").fill("DEMO-DOCUMENT");
  await docCard.getByLabel("SHA-256 скачанной копии").fill(createHash("sha256").update(pdf).digest("hex"));
  await button(docCard,"Зафиксировать решение").click();
  await expect(docCard.getByText("Ручное подтверждение",{exact:true})).toBeVisible();
  await button(syllabusCard,"Решение по строке").click();
  await syllabusCard.getByLabel("Основание решения").fill("Репетиция сверки силлабуса");
  await syllabusCard.getByLabel("Доказательство проверки в Edu").fill("DEMO-SYLLABUS");
  await button(syllabusCard,"Зафиксировать решение").click();
  await expect(syllabusCard.getByText("Завершено",{exact:true})).toBeVisible();
  await expect(responsible.getByText("Осталось: 0",{exact:true})).toBeVisible();
  expect((await teacher.request.get("/api/transfer/accounts/"+owner+"/history")).status()).toBe(403);
  await screen(responsible,"dependencies-1440");
});
