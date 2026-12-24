import { useEffect, useRef } from "react";
import { ArrowRight, CalendarDays, ChevronLeft, ChevronRight, Clock3, MapPin, UsersRound, X } from "lucide-react";
import { Link, useLocation, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "../../shared/api";
import { addDays, addMonths, DEMO_DATE, formatDate, monthDays, weekDays } from "../../shared/dates";
import { BackLink, Empty, LessonMeta, PageHeading, QueryState } from "../../shared/ui";
import { ReadState } from "../edu/SourceState";
import { useAuth } from "../auth/Auth";
import { lessonLabel, lessonTheme, lessonTitle } from "./lessonLabels";

const VIEWS = [
  ["list", "Список"], ["day", "День"], ["week", "Неделя"], ["month", "Месяц"],
];
const weekdays = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

function Selector({ items, value, onChange, label }) {
  return <div className="segmented" role="group" aria-label={label}>
    {items.map(([key, text]) => <button type="button" key={key} aria-pressed={value === key} onClick={() => onChange(key)} className={value === key ? "selected" : ""}>{text}</button>)}
  </div>;
}

function ListView({ lessons, openLesson }) {
  return <div className="list-view" data-testid="calendar-list">
    {lessons.map((lesson) => <button key={lesson.id} data-lesson-id={lesson.id} className="lesson-card" onClick={() => openLesson(lesson.id)}>
      <div className="card-time"><strong>{lesson.start_time}</strong><span>{lesson.end_time}</span></div>
      <div className="lesson-card-copy">
        <div className="lesson-card-top"><span className="chip">{lesson.group_name}</span><span className="small-muted">{lesson.meeting_type}</span></div>
        <h3>{lessonTitle(lesson)}</h3>
        {lessonTheme(lesson) && <p className="lesson-theme">{lessonTheme(lesson)}</p>}
        {lesson.module_name && <p>Модуль: {lesson.module_name}</p>}
        <div className="lesson-meta"><span><MapPin size={15} />Ауд. {lesson.room}</span><span>{lesson.teacher_name}</span></div>
      </div>
      <span className="lesson-open">Открыть занятие <ChevronRight size={18} /></span>
    </button>)}
  </div>;
}

function minutes(time) {
  const [h, m] = time.split(":").map(Number);
  return h * 60 + m;
}

function positionEvents(events) {
  const ends = [];
  const positions = [...events].sort((a, b) => a.start_time.localeCompare(b.start_time)).map((event) => {
    const start = minutes(event.start_time);
    const end = minutes(event.end_time);
    let lane = ends.findIndex((value) => value <= start);
    if (lane === -1) lane = ends.length;
    ends[lane] = end;
    return { event, lane, start, end };
  });
  return { positions, lanes: Math.max(1, ends.length) };
}

function Timeline({ data, view, date, openLesson, selectDate }) {
  const days = view === "week" ? weekDays(date) : [date];
  const startHour = Math.min(8, ...data.lessons.map((item) => Math.floor(minutes(item.start_time) / 60)));
  const endHour = Math.max(18, ...data.lessons.map((item) => Math.ceil(minutes(item.end_time) / 60)));
  const hours = Array.from({ length: endHour - startHour }, (_, index) => startHour + index);
  const rowHeight = 59;
  const height = hours.length * rowHeight;
  return <div className={"timeline-scroll " + (view === "week" ? "week-scroll" : "")} data-testid={"calendar-" + view} tabIndex={view === "week" ? 0 : undefined} aria-label={view === "week" ? "Календарь недели" : "Календарь дня"}>
    <div className="timeline" style={{ "--days": days.length, "--hours": hours.length, "--timeline-height": height + "px", "--hour-height": rowHeight + "px" }}>
      <div className="timeline-head"><span className="time-zone">МСК</span>{days.map((day) => <button key={day} className={"timeline-day " + (day === date ? "current-day" : "")} onClick={() => selectDate(day)} aria-label={formatDate(day, { weekday: "long", day: "numeric", month: "long" })}><span>{formatDate(day, { weekday: "short" })}</span><strong>{day.slice(-2)}</strong></button>)}</div>
      <div className="timeline-body">
        <div className="timeline-scale">{hours.map((hour) => <div key={hour}>{String(hour).padStart(2, "0")}:00</div>)}</div>
        {days.map((day) => {
          const { positions, lanes } = positionEvents(data.lessons.filter((lesson) => lesson.date === day));
          return <div className="timeline-column" key={day}>{positions.map(({ event, lane, start, end }) => <button key={event.id} data-lesson-id={event.id} className="timeline-event" aria-label={lessonLabel(event)} title={lessonLabel(event)} onClick={() => openLesson(event.id)}
            style={{ top: (start - startHour * 60) * rowHeight / 60 + "px", height: Math.max(42, (end - start) * rowHeight / 60 - 3) + "px", left: "calc(" + (lane * 100 / lanes) + "% + 3px)", width: "calc(" + (100 / lanes) + "% - 6px)" }}>
            <span className="event-time">{event.start_time} · {event.group_name}</span><strong>{lessonTitle(event)}</strong>{lessonTheme(event) && <span className="event-theme">{lessonTheme(event)}</span>}<span>Ауд. {event.room}</span>
          </button>)}</div>;
        })}
      </div>
    </div>
  </div>;
}

function Month({ data, date, openLesson, selectDate }) {
  return <div className="month-calendar" data-testid="calendar-month">
    <div className="month-weekdays">{weekdays.map((name) => <span key={name}>{name}</span>)}</div>
    <div className="month-grid">{monthDays(date).map((day) => {
      const events = data.lessons.filter((lesson) => lesson.date === day);
      return <div className={"month-cell" + (day.slice(0, 7) !== date.slice(0, 7) ? " other-month" : "") + (day === date ? " current-day" : "")} key={day}>
        <button className="day-number" aria-label={"Открыть день " + formatDate(day, { day: "numeric", month: "long", year: "numeric" })} onClick={() => selectDate(day)}>{Number(day.slice(-2))}</button>
        {events.map((event) => <button key={event.id} data-lesson-id={event.id} className="month-event" onClick={() => openLesson(event.id)} aria-label={lessonLabel(event)} title={lessonLabel(event)}><strong>{event.start_time}</strong><span>{event.group_name}</span><strong className="month-discipline">{lessonTitle(event)}</strong>{lessonTheme(event) && <span className="month-topic">{lessonTheme(event)}</span>}</button>)}
      </div>;
    })}</div>
  </div>;
}

function LessonContent({ lesson, moduleLink, journalLink }) {
  const { user } = useAuth();
  const move = useQuery("/work/lessons/" + encodeURIComponent(lesson.id) + "/move");
  const request = move.data?.request;
  return <>
    <span className="chip">{lesson.meeting_type}</span>
    <h2 id="lesson-title">{lessonTitle(lesson)}</h2>
    {lessonTheme(lesson) && <p className="lesson-detail-theme">{lessonTheme(lesson)}</p>}
    <p className="lesson-detail-date">{formatDate(lesson.date, { weekday: "long", day: "numeric", month: "long" })}</p>
    <dl className="details-grid lesson-details">
      <div><dt><Clock3 size={16} />Время</dt><dd>{lesson.start_time}–{lesson.end_time}</dd></div>
      <div><dt><MapPin size={16} />Аудитория</dt><dd>{lesson.room}</dd></div>
      <div><dt><UsersRound size={16} />Группа</dt><dd>{lesson.group_name}</dd></div>
      <div><dt>Преподаватель</dt><dd>{lesson.teacher_name}</dd></div>
    </dl>
    <Link className="module-link" to={moduleLink}><span><small>Модуль</small><strong>{lesson.module_name}</strong></span><ChevronRight size={22} /></Link>
    <p className="lesson-description">{lesson.description}</p>
    <div className="lesson-future-actions"><Link className="button primary" to={journalLink}>Открыть журнал</Link>{user.role === "teacher" && <Link className="button secondary" to={journalLink.replace("/journal", "/attendance")}>Посещаемость</Link>}<Link className="button secondary" to={journalLink.replace("/journal", "/move")}>{request ? "Открыть заявку" : user.role === "teacher" ? "Запросить перенос" : "Заявки"}</Link></div>
    {lesson.review_reason && <div className="notice info">{lesson.review_reason}</div>}
    {request && <div className="notice info"><div><strong>{{pending:"Перенос на рассмотрении",approved:"Перенос согласован",rejected:"Перенос отклонён"}[request.status]}</strong>{request.comment && <p>{request.comment}</p>}{request.requires_review && <p>Требуется сверка расписания.</p>}</div></div>}
  </>;
}

function LessonDialog({ id, onClose, from }) {
  const query = useQuery("/lessons/" + encodeURIComponent(id));
  const dialog = useRef(null);
  const closeRef = useRef(null);
  useEffect(() => {
    const previous = document.activeElement;
    closeRef.current?.focus();
    const oldOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const keydown = (event) => {
      if (event.key === "Escape") onClose();
      if (event.key === "Tab") {
        const items = [...dialog.current.querySelectorAll("button:not(:disabled), a[href]")];
        if (!items.length) return;
        if (event.shiftKey && document.activeElement === items[0]) { event.preventDefault(); items.at(-1).focus(); }
        else if (!event.shiftKey && document.activeElement === items.at(-1)) { event.preventDefault(); items[0].focus(); }
      }
    };
    document.addEventListener("keydown", keydown);
    return () => { document.body.style.overflow = oldOverflow; document.removeEventListener("keydown", keydown); previous?.focus?.(); };
  }, [id]);
  return <div className="modal-overlay" onClick={onClose}><section ref={dialog} className="lesson-dialog" role="dialog" aria-modal="true" aria-label="Карточка занятия" onClick={(event) => event.stopPropagation()}>
    <button ref={closeRef} className="icon-button dialog-close" aria-label="Закрыть карточку занятия" onClick={onClose}><X size={23} /></button>
    <QueryState query={query}>{(lesson) => <LessonContent lesson={lesson} moduleLink={"/modules/" + lesson.module_id + "?from=" + encodeURIComponent(from)} journalLink={"/lessons/" + lesson.id + "/journal?from=" + encodeURIComponent(from)} />}</QueryState>
  </section></div>;
}

export function SchedulePage() {
  const [params, setParams] = useSearchParams();
  const { user } = useAuth();
  const today = user.calendar_today || DEMO_DATE;
  const location = useLocation();
  const date = /^\d{4}-\d{2}-\d{2}$/.test(params.get("date") || "") && !Number.isNaN(new Date(params.get("date")).getTime()) ? params.get("date") : today;
  const view = VIEWS.some(([key]) => key === params.get("view")) ? params.get("view") : "list";
  const mode = params.get("mode") === "all" ? "all" : "mine";
  const lessonId = params.get("lesson");
  const group = mode === "all" ? params.get("group") || "" : "";
  const teacher = mode === "all" ? params.get("teacher") || "" : "";
  const queryParams = new URLSearchParams({ selected_date: date, view, mode });
  if (group) queryParams.set("group_id", group);
  if (teacher) queryParams.set("teacher_id", teacher);
  const query = useQuery("/schedule?" + queryParams);
  const scrollKey = "edu-schedule-scroll-" + queryParams;
  const restored = useRef(null);
  useEffect(() => {
    if (!query.loading && restored.current !== scrollKey) {
      restored.current = scrollKey;
      const value = sessionStorage.getItem(scrollKey);
      if (value) requestAnimationFrame(() => {
        try {
          const position = JSON.parse(value);
          window.scrollTo(0, position.y || 0);
          const timeline = document.querySelector(".timeline-scroll");
          if (timeline) timeline.scrollLeft = position.x || 0;
        } catch { /* A previously saved position is optional. */ }
      });
    }
  }, [query.loading, scrollKey]);
  function update(values) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(values)) {
      if (!value) next.delete(key); else next.set(key, value);
    }
    setParams(next);
  }
  const openLesson = (id) => {
    sessionStorage.setItem(scrollKey, JSON.stringify({ y: window.scrollY, x: document.querySelector(".timeline-scroll")?.scrollLeft || 0 }));
    update({ lesson: id });
  };
  const step = (direction) => update({ date: view === "month" ? addMonths(date, direction) : addDays(date, direction * (view === "week" ? 7 : 1)), lesson: "" });
  const selectDate = (day) => update({ date: day, view: "day", lesson: "" });
  const dateLabel = view === "month" ? formatDate(date, { month: "long", year: "numeric" })
    : view === "week" ? formatDate(weekDays(date)[0]) + " — " + formatDate(weekDays(date)[6], { day: "numeric", month: "long", year: "numeric" })
      : formatDate(date, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  return <div className="page schedule-page">
    <PageHeading eyebrow="Школа Икс / Учебный процесс" title="Расписание" description={"Учебный год " + (Number(date.slice(0,4)) - (Number(date.slice(5,7)) < 9 ? 1 : 0)) + "–" + (Number(date.slice(0,4)) + (Number(date.slice(5,7)) >= 9 ? 1 : 0))} actions={<button className="button secondary" onClick={() => update({ date: today, lesson: "" })}><CalendarDays size={17} />Сегодня</button>} />
    <section className="panel calendar-panel">
      <div className="calendar-toolbar">
        <div className="toolbar-row"><Selector label="Режим расписания" items={[["mine", "Моё"], ["all", "Общее"]]} value={mode} onChange={(value) => update({ mode: value, lesson: "" })} /><Selector label="Вид календаря" items={VIEWS} value={view} onChange={(value) => update({ view: value, lesson: "" })} /></div>
        <div className="date-row"><div className="date-navigation"><button className="icon-button bordered" aria-label="Предыдущий период" onClick={() => step(-1)}><ChevronLeft size={20} /></button><strong className="date-label">{dateLabel}</strong><button className="icon-button bordered" aria-label="Следующий период" onClick={() => step(1)}><ChevronRight size={20} /></button></div><label className="date-input-label"><span>Дата</span><input aria-label="Выбрать дату" type="date" value={date} min="1900-01-01" max="2100-12-31" onChange={(event) => { if (event.target.value) update({ date: event.target.value, lesson: "" }); }} /></label></div>
        {mode === "all" && <div className="calendar-filters"><label>Группа<select aria-label="Группа" value={group} onChange={(event) => update({ group: event.target.value, lesson: "" })}><option value="">Все группы</option>{query.data?.groups.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label><label>Преподаватель<select aria-label="Преподаватель" value={teacher} onChange={(event) => update({ teacher: event.target.value, lesson: "" })}><option value="">Все преподаватели</option>{query.data?.teachers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label></div>}
      </div>
      <QueryState query={query}>{(data) => <>
        {data.source_states?.length > 0 && <div className="calendar-source">{data.source_states.map(state => <ReadState key={state.source_context + state.period} state={state} period compact />)}</div>}
        <div className="calendar-subheading"><span>{data.lessons.length} {data.lessons.length === 1 ? "занятие" : data.lessons.length >= 2 && data.lessons.length <= 4 ? "занятия" : "занятий"}</span><span>Московское время</span></div>
        {!data.lessons.length && (view === "day" || view === "list") ? <Empty title="На эту дату нет занятий">{data.nearest ? <button className="button secondary" onClick={() => update({ date: data.nearest.date })}>К ближайшей паре <ArrowRight size={16} /></button> : "Выберите другой период или измените фильтры."}</Empty>
          : view === "list" ? <ListView lessons={data.lessons} openLesson={openLesson} /> : view === "month" ? <Month data={data} date={date} openLesson={openLesson} selectDate={selectDate} /> : <Timeline data={data} view={view} date={date} openLesson={openLesson} selectDate={selectDate} />}
      </>}</QueryState>
    </section>
    {lessonId && <LessonDialog id={lessonId} from={location.pathname + location.search} onClose={() => update({ lesson: "" })} />}
  </div>;
}

export function DirectLessonPage() {
  const { id } = useParams();
  const query = useQuery("/lessons/" + encodeURIComponent(id));
  return <QueryState query={query}>{(lesson) => <div className="page narrow"><BackLink to={"/schedule?date=" + lesson.date}>К расписанию</BackLink><section className="panel lesson-standalone"><LessonContent lesson={lesson} moduleLink={"/modules/" + lesson.module_id + "?from=" + encodeURIComponent("/schedule?date=" + lesson.date + "&lesson=" + lesson.id)} journalLink={"/lessons/" + lesson.id + "/journal?from=" + encodeURIComponent("/schedule?date=" + lesson.date + "&lesson=" + lesson.id)} /></section></div>}</QueryState>;
}
