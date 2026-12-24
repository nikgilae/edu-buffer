export const DEMO_DATE = "2026-12-15";
const localCalendar = (value) => new Date(value + "T12:00:00Z");

export function formatDate(value, options = { day: "numeric", month: "long" }) {
  return new Intl.DateTimeFormat("ru-RU", { ...options, timeZone: "UTC" }).format(localCalendar(value));
}

export function addDays(value, count) {
  const date = localCalendar(value);
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

export function addMonths(value, count) {
  const date = localCalendar(value);
  const original = date.getUTCDate();
  date.setUTCDate(1);
  date.setUTCMonth(date.getUTCMonth() + count);
  const last = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0)).getUTCDate();
  date.setUTCDate(Math.min(original, last));
  return date.toISOString().slice(0, 10);
}

export function monday(value) {
  const index = (localCalendar(value).getUTCDay() + 6) % 7;
  return addDays(value, -index);
}

export function monthDays(value) {
  const first = value.slice(0, 7) + "-01";
  const last = addMonths(first, 1);
  const start = monday(first);
  const result = [];
  for (let day = start; day < last || result.length % 7 !== 0; day = addDays(day, 1)) result.push(day);
  return result;
}

export function weekDays(value) {
  return Array.from({ length: 7 }, (_, index) => addDays(monday(value), index));
}

export function expiresLabel(value) {
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
  }).format(new Date(value));
}

export function defaultExpiry() {
  const date = new Date();
  date.setDate(date.getDate() + 14);
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Moscow", year: "numeric", month: "2-digit", day: "2-digit" }).format(date);
}
