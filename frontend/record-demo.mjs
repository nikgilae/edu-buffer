import { chromium, expect } from '@playwright/test';
import { readFileSync, mkdirSync, copyFileSync } from 'node:fs';
import { randomBytes, randomUUID } from 'node:crypto';
import { resolve } from 'node:path';
import { execFileSync } from 'node:child_process';

const baseURL = process.env.EDU_BUFFER_URL || 'http://127.0.0.1:5173';
const credentials = JSON.parse(readFileSync(process.env.EDU_BUFFER_CREDENTIALS || '../.local/demo-credentials.json', 'utf8'));
const output = resolve('../.local/demo-video');
const dsn = process.env.EDU_BUFFER_TEST_DATABASE_URL || `dbname=edu_buffer user=edu_buffer host=${resolve('../.local/postgres-socket')} port=55432`;
const psql = process.env.EDU_BUFFER_PSQL || 'psql';
const mode = execFileSync(psql, [dsn, '-Atc', 'SELECT mode FROM deployment_source WHERE singleton=1'], { encoding: 'utf8' }).trim();
if (mode !== 'fixture') throw new Error('Recording requires a fixture database');
mkdirSync(output, { recursive: true });
const browser = await chromium.launch({ headless: true, slowMo: 230 });
const context = await browser.newContext({ baseURL, locale: 'ru-RU', timezoneId: 'Europe/Moscow',
  viewport: { width: 1440, height: 900 }, recordVideo: { dir: output, size: { width: 1440, height: 900 } } });
const page = await context.newPage();
const username = 'demo.video.' + randomUUID().slice(0, 8);
const password = randomBytes(18).toString('base64url');
const author = 'Алексей Демонстрационный ' + username.slice(-4);
let account;
const button = (name, scope = page) => scope.getByRole('button', { name, exact: true });
const label = (name) => page.getByLabel(name, { exact: true });
const pause = (ms = 3000) => page.waitForTimeout(ms);
async function login(username, password) {
  await page.goto('/login');
  await label('Логин').fill(username);
  await label('Пароль').fill(password);
  await button('Войти в личный кабинет').click();
  await expect(page).not.toHaveURL(/\/login$/);
}
async function logout() {
  await button('Меню профиля').click();
  await button('Выйти').click();
  await expect(page).toHaveURL(/\/login$/);
}
async function received(kind, row, value) {
  await page.getByRole('link', { name: 'Переданные материалы', exact: true }).click();
  const entry = page.locator('.received-row').filter({ hasText: author }).filter({ hasText: kind });
  await entry.click();
  await expect(page.getByText('Передано · v1', { exact: true })).toBeVisible();
  await expect(page.locator(`[data-received-row='${row}']`)).toContainText(value);
  await pause(4000);
}
try {
  const health = await page.request.get('/api/health');
  expect((await health.json()).mode).toBe('demo');
  await login('responsible.demo', credentials['responsible.demo']);
  await button('Создать учётку').click();
  await label('Имя преподавателя').fill(author);
  await label('Логин').fill(username);
  await label('Временный пароль').fill(password);
  await label('Доступ включительно до').fill(new Date(Date.now() + 14 * 86400000).toISOString().slice(0,10));
  await label('Поиск по названию').fill('Вайб-кодинг');
  await label('Модуль').selectOption('M1');
  await pause();
  await button('Создать учётную запись').click();
  await expect(page.getByRole('status').filter({ hasText: username })).toBeVisible();
  account = (await (await page.request.get('/api/admin/accounts')).json()).find(item => item.login === username);
  await pause();
  await logout();
  await login(username, password);
  await pause();
  await page.getByRole('link', { name: /Подготовить план/ }).click();
  const topics = ['Постановка задачи', 'Разработка прототипа', 'Защита проекта'];
  for (const [index, topic] of topics.entries()) {
    await label('Тема ' + (index + 1)).fill(topic);
    await label('Описание ' + (index + 1)).fill('Практическое задание ' + (index + 1));
  }
  await button('Сохранить черновик').click();
  await expect(page.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  await pause();
  await button('Передать ответственному').click();
  await expect(page.getByText('Передано ответственному · v1', { exact: true }).first()).toBeVisible();
  await pause();
  await page.goto('/schedule?date=2026-12-15&view=list&lesson=L1');
  await page.getByRole('dialog').getByRole('link', { name: 'Запросить перенос' }).click();
  await label('Новая дата').fill('2026-12-17');
  await label('Начало').fill('14:15');
  await label('Окончание').fill('15:50');
  await label('Аудитория').fill('2-201');
  await label('Причина переноса').fill('Занята исходная аудитория');
  await pause();
  await button('Отправить заявку').click();
  await expect(page.getByText('На рассмотрении', { exact: true })).toBeVisible();
  await pause();
  await logout();
  await login('responsible.demo', credentials['responsible.demo']);
  await page.getByRole('link', { name: 'Заявки', exact: true }).click();
  const move = page.locator('.move-card').filter({ hasText: author });
  await expect(move).toHaveCount(1);
  await move.getByLabel('Комментарий ответственного').fill('Согласовано, новая аудитория свободна');
  await button('Согласовать', move).click();
  await expect(move.getByText('Согласовано', { exact: true })).toBeVisible();
  await pause();
  await logout();
  await login(username, password);
  await page.goto('/schedule?date=2026-12-15&view=list&lesson=L1');
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('Согласовано, новая аудитория свободна');
  await pause();
  await dialog.getByRole('link', { name: 'Посещаемость' }).click();
  for (const [id, mark] of [['60001','Присутствовал'],['60002','Отсутствовал'],['60003','Присутствовал']]) {
    await button(mark, page.locator(`[data-work-row='${id}']`)).click();
  }
  await button('Сохранить черновик').click();
  await expect(page.getByText(/Черновик сохранён · ревизия/)).toBeVisible();
  await pause();
  await button('Передать ответственному').click();
  await expect(page.getByText('Передано ответственному · v1', { exact: true }).first()).toBeVisible();
  await pause();
  await logout();
  await login('responsible.demo', credentials['responsible.demo']);
  await received('Тематический план', 'P2', topics[1]);
  await received('Посещаемость', '60002', 'Отсутствовал');
  await page.getByRole('link', { name: 'К переданным материалам' }).click();
  await expect(page.locator('.received-row').filter({ hasText: author })).toHaveCount(2);
  await pause(2700);
  await page.getByRole('link', { name: 'Сверка и перенос', exact: true }).click();
  await page.locator(`[data-transfer-account='${username}']`).click();
  await label('Штатный userID').fill('90001');
  await label('Штатный teacherID').selectOption('10001');
  await label('Основание сопоставления').fill('Вымышленный профиль демонстрации');
  await button('Подтвердить профиль').click();
  await expect(page.getByText('Сопоставлено', { exact: true })).toBeVisible();
  const prepare = async (kind) => {
    const item = page.locator(`[data-transfer-kind='${kind}']`);
    await item.getByRole('button', { name: /^Сверить строки/ }).click();
    await button('Подтвердить сверку', item).click();
    await expect(item.getByText(/Осталось строк:/)).toBeVisible();
    return item;
  };
  for (const kind of ['plan', 'attendance']) {
    const item = await prepare(kind);
    await button('Передать оставшиеся строки', item).click();
    await expect(item.getByText('Завершено', { exact: true })).toBeVisible();
    await pause(2000);
  }
  const transferMove = await prepare('move');
  await button('Решение по строке', transferMove).click();
  await transferMove.getByLabel('Основание решения').fill('Репетиция ручного переноса');
  await transferMove.getByLabel('Внешний ID или доказательство сверки').fill('DEMO-L1');
  await button('Зафиксировать решение', transferMove).click();
  await expect(transferMove.getByText('Ручное подтверждение', { exact: true })).toBeVisible();
  await expect(page.getByText('Осталось: 0', { exact: true })).toBeVisible();
  await label('Основание завершения перехода').fill('Демонстрационная сверка завершена');
  await button('Завершить переход и закрыть доступ').click();
  await expect(page.getByText('Переход завершён', { exact: true })).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0));
  await pause(3500);
  console.log('P1: выдача доступа, темплан, заявка, посещаемость, версии, имитация переноса и закрытие доступа проверены.');
} finally {
  const videoPath = await page.video().path();
  await context.close();
  copyFileSync(videoPath, resolve(output,'p1.webm'));
  await browser.close();
  if (account) {
    if (!/^[a-f0-9-]{36}$/.test(account.id)) throw new Error('Unexpected account ID');
    const id = `'${account.id}'::uuid`;
    execFileSync(psql, [dsn,'-v','ON_ERROR_STOP=1','-c',
      `BEGIN; DELETE FROM transfer_audit WHERE account_id=${id}; DELETE FROM transfer_rows WHERE job_id IN (SELECT id FROM transfer_jobs WHERE account_id=${id}); DELETE FROM transfer_jobs WHERE account_id=${id}; DELETE FROM simulated_values WHERE account_id=${id}; DELETE FROM transfer_profiles WHERE account_id=${id}; DELETE FROM work_versions WHERE author_id=${id}; DELETE FROM work_drafts WHERE owner_id=${id}; DELETE FROM move_requests WHERE author_id=${id}; DELETE FROM accounts WHERE id=${id}; COMMIT;`], {stdio:'pipe'});
  }
}
