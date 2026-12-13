import { useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { ChevronRight } from 'lucide-react';

/** 返回个股前所在的历史记录时，先还原展开的名单，再由复盘页恢复滚动位置。 */
export function ReviewSection({ id, day, title, summary, children }: {
  id: string;
  day: string;
  title: string;
  summary?: string;
  children: ReactNode;
}) {
  const location = useLocation();
  const key = `workbench-section:${location.key}:${day}:${id}`;
  const [expanded, setExpanded] = useState(() => {
    try {
      return location.hash === `#${id}` || sessionStorage.getItem(key) === 'open';
    } catch {
      return false;
    }
  });

  return (
    <details
      id={id}
      className="group/review scroll-mt-4 border-b border-border px-1"
      open={expanded}
      onToggle={(event) => {
        const open = event.currentTarget.open;
        setExpanded(open);
        try {
          if (open) sessionStorage.setItem(key, 'open');
          else sessionStorage.removeItem(key);
        } catch {
          // 隐私模式下仍可正常展开，只是不跨页面记忆。
        }
      }}
    >
      <summary className="flex min-h-12 cursor-pointer list-none items-center gap-2 rounded-md px-2 py-2 hover:bg-accent focus-visible:outline-primary [&::-webkit-details-marker]:hidden">
        <ChevronRight aria-hidden className="size-4 shrink-0 text-primary group-open/review:rotate-90" />
        <span className="shrink-0 text-sm font-semibold text-foreground">{title}</span>
        <span className="ml-auto text-right text-xs text-muted-foreground tabular-nums">{summary}</span>
      </summary>
      {expanded ? <div className="min-w-0 overflow-x-auto px-2 pt-2 pb-4">{children}</div> : null}
    </details>
  );
}
