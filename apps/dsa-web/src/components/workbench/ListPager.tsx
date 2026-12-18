export function ListPager({
  page,
  pageCount,
  total,
  unit = '只',
  onPageChange,
  className = '',
}: {
  page: number;
  pageCount: number;
  total: number;
  unit?: string;
  onPageChange: (page: number) => void;
  className?: string;
}) {
  if (pageCount <= 1) return null;
  const safePage = Math.min(Math.max(1, page), pageCount);
  const buttonClass = 'rounded border border-input px-2 py-0.5 text-xs text-foreground hover:bg-accent disabled:cursor-not-allowed disabled:opacity-40';
  return (
    <div className={`mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground ${className}`}>
      <span>
        第 {safePage} / {pageCount} 页 · 共 {total} {unit}
      </span>
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          className={buttonClass}
          disabled={safePage <= 1}
          onClick={() => onPageChange(safePage - 1)}
        >
          上一页
        </button>
        <span className="min-w-10 text-center tabular-nums text-foreground">{safePage} / {pageCount}</span>
        <button
          type="button"
          className={buttonClass}
          disabled={safePage >= pageCount}
          onClick={() => onPageChange(safePage + 1)}
        >
          下一页
        </button>
      </div>
    </div>
  );
}
