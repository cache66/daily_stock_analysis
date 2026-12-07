import type { MouseEvent } from 'react';
import { useNavigate } from 'react-router-dom';

/**
 * 「返回工作台」优先按浏览器后退走：回到 /workbench 时是 POP，
 * 页面可以按 history entry 恢复原来的滚动位置；直接打开子页面时仍走 href。
 */
export function useWorkbenchBack() {
  const navigate = useNavigate();
  return (event: MouseEvent<HTMLAnchorElement>) => {
    // 保留新标签页 / 新窗口打开：带修饰键或非左键时不拦截
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    const idx = (window.history.state as { idx?: number } | null)?.idx ?? 0;
    if (idx <= 0) return;
    event.preventDefault();
    navigate(-1);
  };
}
