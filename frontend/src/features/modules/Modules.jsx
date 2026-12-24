import { useState } from "react";
import { ArrowRight, BookOpen, CalendarDays, ChevronDown, UsersRound } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "../../shared/api";
import { BackLink, Empty, LessonMeta, PageHeading, QueryState } from "../../shared/ui";
import { ReadState, sourceLabel } from "../edu/SourceState";

import { useAuth } from "../auth/Auth";
import { DraftEditor } from "../work/DraftEditor";

export function ModulesPage() {
  const query = useQuery("/modules");
  return <QueryState query={query}>{(modules) => <div className="page">
    <PageHeading eyebrow="Школа Икс / Учебные модули" title="Мои модули" />
    <div className="module-grid">{modules.map((module) => <Link className="panel module-card" key={module.id} to={"/modules/" + module.id}>
      <div className="module-icon"><BookOpen size={26} /></div><h2>{module.name}</h2><p>{module.annotation}</p><span className="small-muted">{sourceLabel(module.source_context)}</span><div className="lesson-meta"><span><UsersRound size={16} />{module.groups.map((g) => g.name).join(", ")}</span><span><CalendarDays size={16} />{module.semester}</span></div><span className="text-link">Открыть модуль <ArrowRight size={17} /></span>
    </Link>)}</div>
    {!modules.length && <Empty title="Нет назначенных модулей">Обратитесь к Даниилу.</Empty>}
  </div>}</QueryState>;
}

function Accordion({ title, summary, children, initiallyOpen = false, keepMounted = false }) {
  const [open, setOpen] = useState(initiallyOpen);
  return <section className="accordion panel"><button className="accordion-header" aria-expanded={open} onClick={() => setOpen(!open)}><strong>{title}</strong><span className="accordion-summary">{summary}</span><ChevronDown className={open ? "rotated" : ""} size={19} /></button>{(open || keepMounted) && <div className="accordion-content" hidden={!open}>{children}</div>}</section>;
}

function ModuleDetail({ data, from, section }) {
  const { user } = useAuth();
  return <div className="page">
    <BackLink to={from || "/modules"}>{from ? "К занятию" : "К модулям"}</BackLink>
    <PageHeading eyebrow="Школа Икс / Модуль" title={data.name} description={data.groups.map((g) => g.name).join(", ") + " · " + data.semester} />
    <section className="panel annotation"><h2>Аннотация</h2><p>{data.annotation}</p>{data.source_context && <ReadState context={data.source_context} state={{ ...data.source_state, last_success_at: data.synced_at }} />}{data.catalog_active === false && <p className="notice info">Модуль отсутствует в последнем каталоге Edu. Требуется сверка.</p>}</section>
    <Accordion title="Основная информация" summary={data.groups.length + " группы"} initiallyOpen={section === "info"}>
      <dl className="details-grid"><div><dt>Учебный год</dt><dd>{data.academic_year}</dd></div><div><dt>Семестр</dt><dd>{data.semester}</dd></div><div><dt>Подразделение</dt><dd>{data.education_space}</dd></div><div><dt>Группы</dt><dd>{data.groups.map((group) => group.name).join(", ")}</dd></div></dl>
    </Accordion>
    <Accordion title="Тематический план" summary={data.plan.length + " занятия"} initiallyOpen={true} keepMounted>
      {user.role === "teacher" ? <DraftEditor kind="plan" target={data.id} /> : <>
      <div className="plan-grid">{data.plan.map((row) => <article className="plan-row" key={row.plan_row_id}><span className="plan-number">{row.position}</span><div><strong>{row.topic}</strong><p>{row.discipline}</p><p>{row.description}</p><div className="plan-meta"><span>{row.meeting_type}</span><span>{row.hours} ч.</span><span>{row.teacher_name}</span></div></div></article>)}</div>
      {!data.plan.length && <Empty title="План пока пуст" />}
      <Link className="text-link" to="/received">Переданные версии <ArrowRight size={16} /></Link></>}
    </Accordion>
    <Accordion title="Расписание модуля" summary={data.lessons.length + " занятия"}>
      {data.lessons.map((lesson) => <Link className="module-lesson" key={lesson.id} to={"/schedule?date=" + lesson.date + "&view=list&lesson=" + lesson.id}><strong>{lesson.topic}</strong><LessonMeta lesson={lesson} includeDate /><ArrowRight size={17} /></Link>)}
    </Accordion>
    <Accordion title="Журнал посещаемости" summary={user.role === "teacher" ? "Отметки" : "Чтение"}>{data.lessons.map(lesson => <Link key={lesson.id} className="module-lesson" to={"/lessons/" + lesson.id + (user.role === "teacher" ? "/attendance" : "/journal") + "?from=" + encodeURIComponent("/modules/" + data.id)}><strong>{lesson.topic}</strong><LessonMeta lesson={lesson} includeDate /><ArrowRight size={17} /></Link>)}</Accordion>
    {[["Контрольные мероприятия","events"],["Образовательные результаты","grades"],["Документы и силлабус","documents"]].map(([title,section]) => <Accordion key={section} title={title} summary="Открыть"><Link className="button secondary" to={user.role==="teacher" ? "/modules/"+data.id+"/materials/"+section : "/received-materials"}>Открыть раздел <ArrowRight size={17}/></Link></Accordion>)}
  </div>;
}

export function ModulePage() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const from = params.get("from");
  const allowedFrom = from && (from === "/schedule" || from.startsWith("/schedule?")) ? from : null;
  const query = useQuery("/modules/" + encodeURIComponent(id));
  return <QueryState query={query}>{(data) => <ModuleDetail key={id} data={data} from={allowedFrom} section={params.get("section")} />}</QueryState>;
}
