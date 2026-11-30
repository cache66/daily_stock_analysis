import { useState } from 'react';
import { REVIEW_DELAY_DAYS } from '../../api/workbench';
import type { TrackReviewTarget } from '../../api/workbench';
import type { useTrackReviewActions } from '../../hooks/useTrackReviewActions';
import { Tooltip } from '../common';

type ReviewActions = ReturnType<typeof useTrackReviewActions>;

export function TrackReviewFeedback({ actions }: { actions: ReviewActions }) {
  return (
    <>
      {actions.error ? <p role="alert" className="my-1 text-xs text-[hsl(var(--color-danger-alert-text))]">{actions.error}</p> : null}
      {actions.lastAction ? (
        <div role="status" className="my-2 flex flex-wrap items-center gap-2 text-xs">
          <span>已处理这条跟踪：{actions.lastAction.label}</span>
          <button
            type="button"
            className="text-primary underline disabled:opacity-50"
            disabled={actions.busyTrack !== null}
            onClick={() => void actions.undo()}
          >
            撤销
          </button>
          <button type="button" className="text-muted-foreground" onClick={actions.dismiss}>
            忽略
          </button>
        </div>
      ) : null}
    </>
  );
}

export function TrackReviewActions({ track, actions }: { track: TrackReviewTarget; actions: ReviewActions }) {
  const [closing, setClosing] = useState(false);
  const [note, setNote] = useState('');
  const disabled = actions.busyTrack !== null;

  return (
    <span className="inline-flex flex-wrap items-center gap-1" role="group" aria-label={`处理跟踪 ${track.hypothesis_key}`}>
      <button
        type="button"
        disabled={disabled}
        className="rounded border border-input px-2 py-1 text-xs hover:bg-accent disabled:opacity-50"
        onClick={() => void actions.run(track, 'continue')}
      >
        {track.status === 'pending' ? '确认跟踪' : track.status === 'quiescent' ? '恢复跟踪' : '继续跟踪'}
      </button>
      <Tooltip content="只顺延复核日期，不确认待定假设，也不恢复已降频跟踪">
        <button
          type="button"
          disabled={disabled}
          className="rounded border border-input px-2 py-1 text-xs hover:bg-accent disabled:opacity-50"
          onClick={() => void actions.run(track, 'extend')}
        >
          延后 {REVIEW_DELAY_DAYS} 天
        </button>
      </Tooltip>
      <button
        type="button"
        disabled={disabled}
        className="rounded border border-input px-2 py-1 text-xs text-[hsl(var(--color-danger-alert-text))] hover:bg-accent disabled:opacity-50"
        onClick={() => setClosing(!closing)}
      >
        停止
      </button>
      {closing ? (
        <span className="inline-flex flex-wrap items-center gap-1">
          <input
            aria-label={`停止 ${track.hypothesis_key} 的原因`}
            value={note}
            maxLength={1000}
            placeholder="停止原因（必填）"
            onChange={(event) => setNote(event.target.value)}
            className="min-w-0 rounded border border-input bg-background px-2 py-1 text-xs"
          />
          <button
            type="button"
            disabled={disabled || !note.trim()}
            className="text-xs text-[hsl(var(--color-danger-alert-text))] underline disabled:opacity-50"
            onClick={async () => {
              if (await actions.run(track, 'close', note.trim())) setClosing(false);
            }}
          >
            确认停止
          </button>
          <button type="button" disabled={disabled} className="text-xs underline" onClick={() => setClosing(false)}>
            取消
          </button>
        </span>
      ) : null}
    </span>
  );
}
