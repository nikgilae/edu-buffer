import { AlertCircle, ArrowLeft, CalendarDays, Clock3, MapPin, UsersRound } from "lucide-react";
import { Link } from "react-router-dom";
import { formatDate } from "./dates";

export function QueryState({ query, children }) {
  if (query.loading) return <div className="loading" role="status">Загрузка…</div>;
  if (query.error) return <div className="notice error" role="alert"><AlertCircle size={19} /><div>{query.error}<button className="text-button" onClick={query.reload}>Повторить</button></div></div>;
  return children(query.data);
}

export function PageHeading({ eyebrow, title, description, actions }) {
  return <div className="page-heading">
    <div>{eyebrow && <div className="eyebrow">{eyebrow}</div>}<h1>{title}</h1>{description && <p>{description}</p>}</div>
    {actions && <div className="heading-actions">{actions}</div>}
  </div>;
}

export function BackLink({ to, children = "Назад" }) {
  return <Link className="back-link" to={to}><ArrowLeft size={17} />{children}</Link>;
}

export function LessonMeta({ lesson, includeDate = false }) {
  return <div className="lesson-meta">
    {includeDate && <span><CalendarDays size={15} />{formatDate(lesson.date)}</span>}
    <span><Clock3 size={15} />{lesson.start_time}–{lesson.end_time}</span>
    <span><UsersRound size={15} />{lesson.group_name}</span><span><MapPin size={15} />{lesson.room}</span>
  </div>;
}

export function Empty({ title, children }) {
  return <div className="empty"><CalendarDays size={32} strokeWidth={1.5} /><strong>{title}</strong>{children && <p>{children}</p>}</div>;
}

export function Status({ children, variant = "neutral" }) {
  return <span className={"status " + variant}><span aria-hidden="true" />{children}</span>;
}
