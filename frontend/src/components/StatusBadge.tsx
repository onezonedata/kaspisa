import { BADGE_LOOK, type BadgeStatus } from "@/lib/status-badge";

/**
 * Плашка статуса: цвет, фигура и текст. Фигура нарисована в CSS и скрыта от чтения с экрана;
 * `data-tone` у плашек проверки сохранён для цвета строки «Проверка».
 */
export function StatusBadge({ status, children }: { status: BadgeStatus; children: string }) {
  const { tone, shape } = BADGE_LOOK[status];
  const checkTone = status.startsWith("check-") ? status.slice("check-".length) : undefined;
  return (
    <span className="status-badge" data-status={status} data-badge-tone={tone} data-tone={checkTone}>
      <span className="status-glyph" data-shape={shape} aria-hidden="true"></span>
      {children}
    </span>
  );
}
