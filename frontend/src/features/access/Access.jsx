import { Link } from "react-router-dom";
import { useState } from "react";
import { ArrowRight, CheckCircle2, ChevronDown, Eye, EyeOff, Plus, Search, ShieldCheck, UserRoundPlus, X } from "lucide-react";
import { api, useQuery } from "../../shared/api";
import { defaultExpiry, expiresLabel, formatDate } from "../../shared/dates";
import { Empty, PageHeading, QueryState, Status } from "../../shared/ui";
import { SourceAdmin, sourceLabel } from "../edu/SourceState";

const statuses = { active: ["Действует", "success"], revoked: ["Отозван", "neutral"], expired: ["Истёк", "warning"] };

function NewAccountForm({ catalog, onCreated, onCancel }) {
  const [form, setForm] = useState({ display_name: "", login: "", password: "", expires_on: defaultExpiry(), module_id: "" });
  const [search, setSearch] = useState("");
  const [groupLimit, setGroupLimit] = useState(false);
  const [lessonLimit, setLessonLimit] = useState(false);
  const [groupIds, setGroupIds] = useState([]);
  const [lessonIds, setLessonIds] = useState([]);
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const selected = catalog.find((module) => module.id === form.module_id);
  const matching = catalog.filter((module) => (module.name + " " + module.academic_year).toLowerCase().includes(search.toLowerCase()));
  const eligibleLessons = selected?.lessons.filter((lesson) => !groupLimit || groupIds.includes(lesson.group_id)) || [];
  const set = (key, value) => setForm((previous) => ({ ...previous, [key]: value }));
  function selectModule(id) {
    set("module_id", id);
    setGroupIds([]);
    setLessonIds([]);
    setGroupLimit(false);
    setLessonLimit(false);
  }
  async function submit(event) {
    event.preventDefault();
    setError("");
    if (!selected) { setError("Выберите модуль"); return; }
    if ((groupLimit && !groupIds.length) || (lessonLimit && !lessonIds.length)) { setError("Выберите хотя бы одну группу или занятие при включённом ограничении"); return; }
    setBusy(true);
    try {
      const account = await api("/admin/accounts", { method: "POST", body: {
        ...form, group_ids: groupLimit ? groupIds : null, lesson_ids: lessonLimit ? lessonIds : null,
      } });
      onCreated(account, selected.name);
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  return <section className="panel access-form-panel">
    <div className="section-heading"><div className="panel-heading"><UserRoundPlus size={21} /><h2>Новая учётная запись</h2></div><button type="button" className="icon-button" onClick={onCancel} aria-label="Закрыть форму"><X size={21} /></button></div>
    <form onSubmit={submit} className="access-form">
      <div className="form-grid">
        <label>Имя преподавателя<input required minLength={2} maxLength={100} value={form.display_name} onChange={(event) => set("display_name", event.target.value)} placeholder="Имя Фамилия" /></label>
        <label>Логин<input required pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]{2,63}" autoComplete="off" value={form.login} onChange={(event) => set("login", event.target.value)} placeholder="teacher.name" /></label>
        <label>Временный пароль<div className="password-control"><input required minLength={8} maxLength={128} type={visible ? "text" : "password"} autoComplete="new-password" value={form.password} onChange={(event) => set("password", event.target.value)} placeholder="Не менее 8 символов" /><button type="button" className="icon-button" aria-label={visible ? "Скрыть пароль" : "Показать пароль"} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={18} /> : <Eye size={18} />}</button></div></label>
        <label>Доступ включительно до<input type="date" required value={form.expires_on} onChange={(event) => set("expires_on", event.target.value)} /></label>
      </div>
      <div className="form-section"><h3>Назначение модуля</h3>
        <label>Поиск по названию<div className="search-field"><Search size={18} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Найти модуль" /></div></label>
        <label>Модуль<select aria-label="Модуль" required value={form.module_id} onChange={(event) => selectModule(event.target.value)}><option value="">Выберите модуль</option>{(selected && !matching.some((item) => item.id === selected.id) ? [selected, ...matching] : matching).map((module) => <option key={module.id} value={module.id}>{module.name} · {module.academic_year} · {module.semester} · {module.education_space} · {sourceLabel(module.source_context)}</option>)}</select></label>
        {selected && <div className="assignment-summary"><ShieldCheck size={18} /><div><strong>{selected.name}</strong><small>{selected.education_space} · {selected.academic_year} · {selected.groups.map((g) => g.name).join(", ")}</small></div></div>}
        {selected && <details className="scope-details"><summary>Ограничить группы или занятия <ChevronDown size={16} /></summary>
          <label className="checkbox-label"><input type="checkbox" checked={groupLimit} onChange={(event) => { setGroupLimit(event.target.checked); setLessonIds([]); }} />Выбрать конкретные группы</label>
          {groupLimit && <div className="checkbox-grid">{selected.groups.map((g) => <label key={g.id} className="checkbox-label"><input type="checkbox" checked={groupIds.includes(g.id)} onChange={(event) => { setGroupIds(event.target.checked ? [...groupIds, g.id] : groupIds.filter((id) => id !== g.id)); setLessonIds([]); }} />{g.name}</label>)}</div>}
          <label className="checkbox-label"><input type="checkbox" checked={lessonLimit} onChange={(event) => setLessonLimit(event.target.checked)} />Выбрать конкретные занятия</label>
          {lessonLimit && <div className="checkbox-grid">{eligibleLessons.map((lesson) => <label key={lesson.id} className="checkbox-label"><input type="checkbox" checked={lessonIds.includes(lesson.id)} onChange={(event) => setLessonIds(event.target.checked ? [...lessonIds, lesson.id] : lessonIds.filter((id) => id !== lesson.id))} />{formatDate(lesson.date)} · {lesson.start_time} · {lesson.group_name} · {lesson.topic}</label>)}</div>}
        </details>}
      </div>
      {error && <div className="notice error" role="alert">{error}</div>}
      <div className="form-actions"><button className="button primary" disabled={busy}>{busy ? "Создаём…" : "Создать учётную запись"}<ArrowRight size={17} /></button><button className="button secondary" type="button" onClick={onCancel}>Отмена</button></div>
    </form>
  </section>;
}

function AccountList({ accounts, reload }) {
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  async function revoke(id) {
    setError("");
    try { await api("/admin/accounts/" + id + "/revoke", { method: "POST" }); setPending(""); reload(); }
    catch (err) { setError(err.message); }
  }
  return <section className="panel account-list"><div className="section-heading"><h2>Преподаватели</h2><span className="small-muted">{accounts.length} учётных записей</span></div>
    {error && <div className="notice error" role="alert">{error}</div>}
    {accounts.map((account) => <article key={account.id} className="account-row" data-account-login={account.login}>
      <span className="account-avatar">{account.display_name[0]?.toUpperCase()}</span><div className="account-identity"><strong>{account.display_name}</strong><span>{account.login}</span></div>
      <div className="account-module"><small>Модуль</small><strong>{account.module_name || "Без назначения"}</strong><small>{account.group_ids || account.lesson_ids ? "Ограниченный доступ" : "Все занятия модуля"}</small></div>
      <div className="account-expiry"><small>Доступ до (МСК)</small><strong>{expiresLabel(account.expires_at)}</strong><Status variant={statuses[account.status][1]}>{statuses[account.status][0]}</Status></div>
      <div className="account-actions"><Link className="button secondary" to={"/transfer/"+account.id}>Сверка</Link>{account.status === "active" && (pending === account.id ? <><button className="button danger" onClick={() => revoke(account.id)}>Подтвердить отзыв</button><button className="text-button" onClick={() => setPending("")}>Отмена</button></> : <button className="button secondary" onClick={() => setPending(account.id)}>Отозвать доступ</button>)}</div>
    </article>)}
    {!accounts.length && <Empty title="Учётных записей пока нет">Создайте первую учётку преподавателя.</Empty>}
  </section>;
}

export function AccessPage() {
  const accounts = useQuery("/admin/accounts");
  const catalog = useQuery("/admin/catalog");
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState(null);
  return <div className="page access-page">
    <PageHeading eyebrow="Школа Икс / Управление доступом" title="Учётные записи преподавателей" description="Выдавайте временный доступ только к назначенному модулю." actions={<button className="button primary" onClick={() => {setCreating(true); setCreated(null);}}><Plus size={19} />Создать учётку</button>} />
    <SourceAdmin onUpdated={() => { accounts.reload(); catalog.reload(); }} />
    {created && <div className="notice success-notice" role="status"><CheckCircle2 size={21} /><div><strong>Учётная запись {created.login} создана</strong><p>Назначен модуль «{created.module}». Передайте преподавателю заданные данные для входа.</p></div></div>}
    {creating && <QueryState query={catalog}>{(modules) => <NewAccountForm catalog={modules} onCancel={() => setCreating(false)} onCreated={(account, module) => { setCreated({ login: account.login, module }); setCreating(false); accounts.reload(); }} />}</QueryState>}
    <QueryState query={accounts}>{(data) => <AccountList accounts={data} reload={accounts.reload} />}</QueryState>
  </div>;
}
