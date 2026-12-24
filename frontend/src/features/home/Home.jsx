import { ArrowRight, BookOpen, CalendarDays, CalendarClock, ClipboardList, UserRound } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth/Auth";
import { useQuery } from "../../shared/api";
import { formatDate } from "../../shared/dates";
import { Empty, LessonMeta, PageHeading, QueryState } from "../../shared/ui";

function Guide({ module, lesson, topic }) {
  const nextLink = lesson ? "/schedule?date=" + lesson.date + "&view=list&lesson=" + lesson.id : "/schedule";
  const items = [
    { id: "plan", icon: BookOpen, title: "Подготовить план", detail: "Мои модули → Тематический план", contact: "Владелец модуля", link: module ? "/modules/" + module.id + "?section=plan" : "/modules" },
    { id: "request", icon: CalendarClock, title: "Запросить перенос", detail: "Расписание → Карточка занятия", contact: "Согласующий расписание", link: lesson ? "/lessons/" + lesson.id + "/move?from=" + encodeURIComponent(nextLink) : nextLink },
    { id: "attendance", icon: ClipboardList, title: "Отметить посещаемость", detail: "Расписание → Карточка занятия → Журнал", contact: "Получатель ведомости", link: lesson ? "/lessons/" + lesson.id + "/attendance?from=" + encodeURIComponent(nextLink) : nextLink },
  ];
  return <section className="guide" aria-label="Памятка преподавателя">
    <h2>Памятка преподавателя</h2>
    {items.map(({ id, icon: Icon, title, detail, contact, link }) => <Link key={id} to={link} className={"guide-row" + (topic === id ? " guide-selected" : "")}><span className="guide-icon"><Icon size={22} /></span><span className="guide-copy"><strong>{title}</strong><small>{detail}</small><span className="guide-contact">{contact}</span></span><ArrowRight size={19} /></Link>)}
    <div className="contact-row"><UserRound size={20} /><div><strong>Даниил Балябин</strong><p>По вопросам временного доступа и назначения модуля</p></div></div>
  </section>;
}

export function HomePage() {
  const { user } = useAuth();
  const query = useQuery("/home");
  return <QueryState query={query}>{({ modules, next_lesson, lessons }) => <div className="page">
    <PageHeading eyebrow="Школа Икс / Главная" title={"Добрый день, " + user.display_name.split(" ")[0] + "!"} description="Ваш рабочий день и учебный модуль" />
    <div className="home-grid">
      <section className="panel next-panel"><div className="panel-heading"><CalendarDays size={20} /><h2>Ближайшая пара</h2></div>
        {next_lesson ? <><div className="next-date">{formatDate(next_lesson.date, { weekday: "long", day: "numeric", month: "long" })} · {next_lesson.start_time}</div><h3>{next_lesson.topic}</h3><p>{next_lesson.module_name}</p><LessonMeta lesson={next_lesson} /><Link className="button primary" to={"/schedule?date=" + next_lesson.date + "&view=list&lesson=" + next_lesson.id}>Открыть занятие <ArrowRight size={17} /></Link></> : <Empty title="Ближайших занятий нет">Откройте расписание, чтобы посмотреть другие даты.</Empty>}
      </section>
      <section className="panel module-preview"><div className="panel-heading"><BookOpen size={20} /><h2>Мой модуль</h2></div>
        {modules.map((module) => <Link className="module-preview-link" key={module.id} to={"/modules/" + module.id}><strong>{module.name}</strong><span>{module.semester}</span><div className="chips">{module.groups.map((group) => <span className="chip" key={group.id}>{group.name}</span>)}</div><span className="text-link">{module.lesson_count} занятия <ArrowRight size={15} /></span></Link>)}
      </section>
    </div>
    <section className="panel upcoming"><div className="section-heading"><h2>Занятия модуля</h2><Link className="text-link" to="/schedule">Расписание <ArrowRight size={15} /></Link></div>
      {lessons.map((lesson) => <Link className="upcoming-row" key={lesson.id} to={"/schedule?date=" + lesson.date + "&view=list&lesson=" + lesson.id}><span className="date-square"><strong>{lesson.date.slice(-2)}</strong><small>{formatDate(lesson.date, { month: "short" })}</small></span><span className="upcoming-name"><strong>{lesson.topic}</strong><LessonMeta lesson={lesson} /></span><ArrowRight size={18} /></Link>)}
      {!lessons.length && <Empty title="Занятия пока отсутствуют" />}
    </section>
    <Guide module={modules[0]} lesson={next_lesson || lessons[0]} />
  </div>}</QueryState>;
}

export function HelpPage() {
  const query = useQuery("/home");
  const [params] = useSearchParams();
  const topic = params.get("topic");
  return <QueryState query={query}>{({ modules, next_lesson, lessons }) => <div className="page narrow">
    <PageHeading eyebrow="Школа Икс / Помощь" title="Памятка и контакты" description="Куда обращаться и где найти нужный раздел" />
    {topic === "documents" && <div className="notice info">Документы и силлабус доступны в разделе «Документы».</div>}
    <Guide module={modules[0]} lesson={next_lesson || lessons[0]} topic={topic} />
  </div>}</QueryState>;
}
