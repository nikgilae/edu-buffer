export function lessonTitle(lesson) {
  if (lesson.calendar_title) return lesson.calendar_title;
  const discipline = lesson.discipline || lesson.module_name || lesson.topic;
  // Old snapshots have no calendar label until they are refreshed.
  return lesson.meeting_type === "Практика" ? "Пр. " + discipline : discipline;
}

export function lessonTheme(lesson) {
  if (lesson.calendar_theme != null) return lesson.calendar_theme;
  if (!lesson.topic) return "";
  return lesson.position > 0 ? `${lesson.position}. ${lesson.topic}` : lesson.topic;
}

export function lessonLabel(lesson) {
  return [lessonTitle(lesson), lessonTheme(lesson), lesson.start_time, lesson.group_name].filter(Boolean).join(", ");
}
