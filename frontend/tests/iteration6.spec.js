import { test, expect } from "@playwright/test";
import { readFileSync, mkdirSync, writeFileSync } from "node:fs";
import { randomBytes, randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";
import { performance } from "node:perf_hooks";

const credentials = JSON.parse(readFileSync(process.env.EDU_BUFFER_CREDENTIALS || "../.local/demo-credentials.json", "utf8"));
const artifacts = resolve(process.env.EDU_BUFFER_ITERATION6_ARTIFACTS || "../artifacts/iteration-6");
mkdirSync(artifacts, { recursive: true });
const baseURL = process.env.EDU_BUFFER_URL || "http://127.0.0.1:5173";
const schedulePath = "/schedule?date=2026-12-15&view=list";
const modulePath = "/modules/M1";
const button = (scope, name) => scope.getByRole("button", { name, exact: true });
const card = (page, kind) => page.locator("[data-transfer-kind='" + kind + "']");
const writeResult = (name, data) => writeFileSync(resolve(artifacts, name), JSON.stringify(data, null, 2) + "\n");

async function json(response) {
  expect(response.ok(), "HTTP " + response.status()).toBe(true);
  return response.json();
}

async function login(page, username, password = credentials[username]) {
  await page.goto("/login");
  await page.getByLabel("Логин", { exact: true }).fill(username);
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  await button(page, "Войти в личный кабинет").click();
  await expect(page).not.toHaveURL(/\/login$/);
}

async function createTeacher(request, suffix = randomUUID().slice(0, 12)) {
  const username = "e2e.pilot." + suffix;
  const password = randomBytes(20).toString("base64url");
  const author = "Преподаватель пилота " + suffix;
  const response = await request.post("/api/admin/accounts", { data: {
    login: username, password, display_name: author, module_id: "M1",
    expires_on: new Date(Date.now() + 14 * 86400000).toISOString().slice(0, 10)
  } });
  expect(response.status()).toBe(201);
  return { ...await response.json(), username, password, author };
}

async function cleanup(request, accounts) {
  for (const account of accounts) {
    await request.post("/api/admin/accounts/" + account.id + "/revoke");
    // All IDs were issued to this test. Never delete existing pilot records.
    expect(account.id).toMatch(/^[a-f0-9-]{36}$/);
    if (!process.env.EDU_BUFFER_TEST_DATABASE_URL) throw new Error("Missing isolated test database URL");
    const id = "'" + account.id + "'::uuid";
    execFileSync(process.env.EDU_BUFFER_PSQL || "psql", [
      process.env.EDU_BUFFER_TEST_DATABASE_URL, "-v", "ON_ERROR_STOP=1", "-c",
      "BEGIN; DELETE FROM transfer_audit WHERE account_id=" + id + ";" +
      "DELETE FROM transfer_rows WHERE job_id IN (SELECT id FROM transfer_jobs WHERE account_id=" + id + ");" +
      "DELETE FROM transfer_jobs WHERE account_id=" + id + ";" +
      "DELETE FROM simulated_values WHERE account_id=" + id + ";" +
      "DELETE FROM transfer_profiles WHERE account_id=" + id + ";" +
      "DELETE FROM work_versions WHERE author_id=" + id + ";" +
      "DELETE FROM work_drafts WHERE owner_id=" + id + ";" +
      "DELETE FROM move_requests WHERE author_id=" + id + ";" +
      "DELETE FROM accounts WHERE id=" + id + "; COMMIT;"
    ], { stdio: "pipe" });
  }
}

function expectedData(run) {
  const plan = ["Постановка задачи", "Прототип", "Защита проекта"].map((topic, index) => ({
    row_id: "P" + (index + 1), external_id: String(71001 + index),
    topic: "Пилот " + run + " — " + topic,
    description: "Практическое задание " + run + "." + (index + 1),
  }));
  const statuses = [
    ["present","absent","present"], ["absent","present","present"], ["present","present","absent"],
    ["absent","absent","present"], ["present","present","present"]
  ][run - 1];
  const attendance = statuses.map((status, index) => ({ student_id: String(60001 + index), status }));
  const move = {
    lesson_id: "L1", group_id: "G1", date: "2026-12-17", start_time: "14:15",
    end_time: "15:50", room: "2-201", reason: "Согласование аудитории " + run,
    comment: "Согласовано для пилота " + run,
  };
  return { plan, attendance, move };
}

function flatValues(data) {
  return Object.fromEntries([
    ...data.plan.flatMap(row => [[row.row_id + ".topic", row.topic], [row.row_id + ".description", row.description]]),
    ...Object.entries(data.move).filter(([key]) => key !== "comment").map(([key,value]) => ["move." + key, value]),
    ...data.attendance.map(row => ["student." + row.student_id, row.status]),
  ]);
}

// Independent local model of the current double-entry workflow. It represents
// transcription between two worksheets, not an actual Edu interface or human timing.
async function manualModel(browser, expected) {
  const context = await browser.newContext();
  try {
    const page = await context.newPage();
    const values = flatValues(expected);
    const fields = Object.keys(values).map(key => '<label>'+key+' <input data-key="'+key+'"></label>').join("<br>");
    await page.setContent('<main><h1>Учебная модель ручной передачи</h1><section id="teacher">'+fields+
      '<button id="submit" onclick="document.getElementById(\'receipt\').hidden=false">Передать</button></section>'+
      '<section id="receipt" hidden><h2>Получатель</h2>'+fields+
      '<label>Решение <input id="comment"></label><button id="accept" onclick="document.getElementById(\'decision\').textContent=document.getElementById(\'comment\').value">Подтвердить</button></section><p id="decision"></p></main>');
    const startTeacher = performance.now();
    for (const [key,value] of Object.entries(values)) await page.locator("#teacher [data-key='"+key+"']").fill(value);
    await page.locator("#submit").click();
    const teacherMS = performance.now() - startTeacher;
    const startResponsible = performance.now();
    for (const key of Object.keys(values)) {
      const input = await page.locator("#teacher [data-key='"+key+"']").inputValue();
      await page.locator("#receipt [data-key='"+key+"']").fill(input);
    }
    await page.locator("#comment").fill(expected.move.comment);
    await page.locator("#accept").click();
    await expect(page.locator("#decision")).toHaveText(expected.move.comment);
    const responsibleMS = performance.now() - startResponsible;
    const copied = await page.locator("#receipt [data-key]").evaluateAll(elements => Object.fromEntries(elements.map(e=>[e.dataset.key,e.value])));
    expect(copied).toEqual(values);
    return { teacher_ms: Math.round(teacherMS), responsible_ms: Math.round(responsibleMS), total_ms: Math.round(teacherMS + responsibleMS), exact: true };
  } finally { await context.close(); }
}

async function prepare(page, kind) {
  const item = card(page, kind);
  await item.getByRole("button", { name: /^Сверить строки/ }).click();
  await button(item, "Подтвердить сверку").click();
  await expect(item.getByText(/Осталось строк:/)).toBeVisible();
  return item;
}

async function bufferModel(teacher, responsible, account, expected, run) {
  let teacherMS = 0, responsibleMS = 0, start = performance.now();
  // Teacher uses the normal home, schedule and module routes.
  await teacher.goto("/");
  await teacher.getByRole("link", { name: /Подготовить план/ }).click();
  for (const [index,row] of expected.plan.entries()) {
    await teacher.getByLabel("Тема " + (index+1), { exact:true }).fill(row.topic);
    await teacher.getByLabel("Описание " + (index+1), { exact:true }).fill(row.description);
  }
  await button(teacher, "Сохранить черновик").click();
  await expect(teacher.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  await button(teacher, "Передать ответственному").click();
  await expect(teacher.getByText("Передано ответственному · v1", {exact:true}).first()).toBeVisible();

  await teacher.goto(schedulePath+"&lesson=L1");
  const original = await json(await teacher.request.get("/api/lessons/L1"));
  const dialog = teacher.getByRole("dialog");
  await dialog.getByRole("link", {name:"Запросить перенос"}).click();
  for (const [label,key] of [["Новая дата","date"],["Начало","start_time"],["Окончание","end_time"],["Аудитория","room"],["Причина переноса","reason"]]) {
    await teacher.getByLabel(label,{exact:true}).fill(expected.move[key]);
  }
  await button(teacher,"Отправить заявку").click();
  await expect(teacher.getByText("На рассмотрении",{exact:true})).toBeVisible();
  teacherMS += performance.now()-start;

  start = performance.now();
  await responsible.goto("/requests");
  const move = responsible.locator(".move-card").filter({hasText:account.author});
  await expect(move).toHaveCount(1);
  await move.getByLabel("Комментарий ответственного").fill(expected.move.comment);
  await button(move,"Согласовать").click();
  await expect(move.getByText("Согласовано",{exact:true})).toBeVisible();
  responsibleMS += performance.now()-start;

  start = performance.now();
  await teacher.goto(schedulePath+"&lesson=L1");
  await expect(dialog).toContainText(expected.move.comment);
  const official = await json(await teacher.request.get("/api/lessons/L1"));
  for (const field of ["date","start_time","end_time","room","group_id","rasp_row_id"]) expect(official[field]).toBe(original[field]);
  await dialog.getByRole("link",{name:"Посещаемость"}).click();
  const mark = row => teacher.locator("[data-work-row='"+row.student_id+"']").getByRole("button",{name:row.status==="present"?"Присутствовал":"Отсутствовал",exact:true});
  for (const row of expected.attendance.slice(0,2)) await mark(row).click();
  await button(teacher,"Сохранить черновик").click();
  await expect(teacher.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  await teacher.reload();
  for (const row of expected.attendance.slice(0,2)) await expect(mark(row)).toHaveAttribute("aria-pressed","true");
  await mark(expected.attendance[2]).click();
  await button(teacher,"Сохранить и передать").click();
  await expect(teacher.getByText("Передано ответственному · v1",{exact:true}).first()).toBeVisible();
  teacherMS += performance.now()-start;

  start = performance.now();
  await responsible.goto("/transfer");
  await responsible.locator("[data-transfer-account='"+account.username+"']").click();
  await responsible.getByLabel("Штатный userID",{exact:true}).fill(String(90000+run));
  await responsible.getByLabel("Штатный teacherID",{exact:true}).selectOption("10001");
  await responsible.getByLabel("Основание сопоставления").fill("Вымышленный профиль пилота");
  await button(responsible,"Подтвердить профиль").click();
  await expect(responsible.getByText("Сопоставлено",{exact:true})).toBeVisible();
  for (const kind of ["plan","attendance"]) {
    const item = await prepare(responsible,kind);
    await button(item,"Передать оставшиеся строки").click();
    await expect(item.getByText("Завершено",{exact:true})).toBeVisible();
  }
  const transferMove = await prepare(responsible,"move");
  await button(transferMove,"Решение по строке").click();
  await transferMove.getByLabel("Основание решения").fill("Репетиция согласованного ручного переноса");
  await transferMove.getByLabel("Внешний ID или доказательство сверки").fill("DEMO-L1-"+run);
  await button(transferMove,"Зафиксировать решение").click();
  await expect(transferMove.getByText("Ручное подтверждение",{exact:true})).toBeVisible();
  await expect(responsible.getByText("Осталось: 0",{exact:true})).toBeVisible();

  // Verify immutable local snapshots and actual simulator readback by exact IDs.
  const endpoint = "/api/transfer/accounts/"+account.id;
  const state = await json(await responsible.request.get(endpoint));
  const plan = state.items.find(i=>i.kind==="plan");
  expect(plan.version).toBe(1);
  expect(plan.job.rows.map(r=>({row_id:r.row_key,external_id:r.target.planRowID,...r.observed}))).toEqual(expected.plan);
  const attendance = state.items.find(i=>i.kind==="attendance");
  expect(attendance.version).toBe(1);
  expect(attendance.job.rows.map(r=>({student_id:r.target.studentID,status:r.observed.status}))).toEqual(expected.attendance);
  for (const row of attendance.job.rows) {
    expect(row.target.raspRowID).toBe("20001");
    expect(row.target.groupID).toBe("30001");
    expect(row.target.dateID).toBe("70001");
  }
  const moves = await json(await responsible.request.get("/api/work/moves"));
  const record = moves.find(m=>m.author_id===account.id);
  expect(record.lesson_id).toBe(expected.move.lesson_id);
  expect(record.original.group_id).toBe(expected.move.group_id);
  expect(record.proposed.date).toBe(expected.move.date);
  expect(record.proposed.start_time).toBe(expected.move.start_time);
  expect(record.proposed.end_time).toBe(expected.move.end_time);
  expect(record.proposed.room).toBe(expected.move.room);
  expect(record.reason).toBe(expected.move.reason);
  expect(record.comment).toBe(expected.move.comment);
  expect(record.status).toBe("approved");
  const audit=await json(await responsible.request.get(endpoint+"/history"));
  expect(audit.some(entry=>entry.action==="manual_resolution"&&entry.detail.reference==="DEMO-L1-"+run)).toBe(true);
  await responsible.getByLabel("Основание завершения перехода").fill("Локальная репетиция завершена");
  await button(responsible,"Завершить переход и закрыть доступ").click();
  await expect(responsible.getByText("Переход завершён",{exact:true})).toBeVisible();
  expect((await teacher.request.get("/api/auth/me")).status()).toBe(401);
  responsibleMS += performance.now()-start;
  if (run===1 || run===5) {
    await responsible.evaluate(()=>window.scrollTo(0,0));
    await responsible.screenshot({path:resolve(artifacts,"pilot-"+run+"-closed.png"),fullPage:true,animations:"disabled"});
  }
  return {teacher_ms:Math.round(teacherMS),responsible_ms:Math.round(responsibleMS),total_ms:Math.round(teacherMS+responsibleMS),
    exact:true, automated_completion:true, plan_rows:3, attendance_rows:3, move_decision:"approved", access_closed:true};
}

for (let run=1;run<=5;run++) {
  test("Пилот "+run+" · три кейса, парный прогон и сверка по ID",async({page,browser})=>{
    test.setTimeout(90000);
    const context=await browser.newContext({baseURL});
    const responsible=await context.newPage();
    let account;
    try {
      await login(responsible,"responsible.demo");
      account=await createTeacher(responsible.request);
      await login(page,account.username,account.password);
      const expected=expectedData(run);
      let manual,buffer;
      if (run%2===1) {
        manual=await manualModel(browser,expected);
        buffer=await bufferModel(page,responsible,account,expected,run);
      } else {
        buffer=await bufferModel(page,responsible,account,expected,run);
        manual=await manualModel(browser,expected);
      }
      writeResult("pilot-run-"+run+".json",{run,order:run%2===1?["manual_model","buffer"]:["buffer","manual_model"],manual_model:manual,buffer});
    } finally {
      if(account)await cleanup(responsible.request,[account]);
      await context.close();
    }
  });
}

function statistics(values,limit) {
  const sorted=[...values].sort((a,b)=>a-b);
  const percentile=p=>sorted[Math.ceil(p*sorted.length)-1];
  return {count:values.length,within_limit:values.filter(v=>v<=limit).length,limit_ms:limit,
    median_ms:Math.round((sorted[(sorted.length-1)>>1]+sorted[sorted.length>>1])/2),p95_ms:Math.round(percentile(.95)),max_ms:Math.round(sorted.at(-1)),samples_ms:values.map(Math.round)};
}

test("Нагрузка · 10 преподавателей, 100 открытий и 100 сохранений",async({browser,playwright})=>{
  test.setTimeout(240000);
  const responsible=await playwright.request.newContext({baseURL});
  const accounts=[],contexts=[];
  try {
    await json(await responsible.post("/api/auth/login",{data:{login:"responsible.demo",password:credentials["responsible.demo"]}}));
    for(let user=0;user<10;user++){
      const account=await createTeacher(responsible,"load."+randomUUID().slice(0,8));
      accounts.push(account);
      const context=await browser.newContext({baseURL,viewport:{width:1280,height:800}});
      contexts.push(context);
      await json(await context.request.post("/api/auth/login",{data:{login:account.username,password:account.password}}));
    }
    const pages=await Promise.all(contexts.map(context=>context.newPage()));
    const opening=[],saving=[],scheduleHTTP=[],saveHTTP=[];
    // Round barriers ensure that ten independent authenticated users start each
    // measured operation together. Navigating to the editor is outside save time.
    for(let round=0;round<10;round++){
      await Promise.all(pages.map(async page=>{
        const begin=performance.now();
        const responseReady=page.waitForResponse(r=>r.url().includes("/api/schedule?") && r.request().method()==="GET");
        await page.goto(schedulePath);
        const response=await responseReady;
        await expect(page.locator("[data-lesson-id]")).toHaveCount(2);
        opening.push(performance.now()-begin);
        await response.finished();
        scheduleHTTP.push(response.request().timing().responseEnd);
      }));
      await Promise.all(pages.map(async(page,index)=>{
        await page.goto(modulePath);
        await page.getByLabel("Тема 1",{exact:true}).fill("Нагрузка "+index+"-"+round);
      }));
      await Promise.all(pages.map(async page=>{
        const begin=performance.now();
        const responseReady=page.waitForResponse(r=>r.url().includes("/api/work/drafts/plan/M1") && r.request().method()==="PUT");
        await button(page,"Сохранить черновик").click();
        const response=await responseReady;
        await expect(page.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
        saving.push(performance.now()-begin);
        await response.finished();
        saveHTTP.push(response.request().timing().responseEnd);
      }));
    }
    expect(opening).toHaveLength(100);
    expect(saving).toHaveLength(100);
    for(const [index,page] of pages.entries()){
      const draft=await json(await page.request.get("/api/work/drafts/plan/M1"));
      expect(draft.rows[0].topic).toBe("Нагрузка "+index+"-9");
    }
    writeResult("performance.json",{concurrent_users:10,rounds:10,url:baseURL,schedule:statistics(opening,2000),save:statistics(saving,1000),schedule_http:statistics(scheduleHTTP,2000),save_http:statistics(saveHTTP,1000)});
  } finally {
    await Promise.all(contexts.map(context=>context.close()));
    await cleanup(responsible,accounts);
    await responsible.dispose();
  }
});
