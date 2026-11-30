import { useState } from 'react';
import { toApiErrorMessage } from '../api/error';
import { REVIEW_DELAY_DAYS, workbenchApi } from '../api/workbench';
import type { TrackReviewDecision, TrackReviewTarget } from '../api/workbench';

const DECISION_LABELS: Record<TrackReviewDecision, string> = {
  continue: '确认／继续跟踪',
  extend: `延后 ${REVIEW_DELAY_DAYS} 天（状态不变）`,
  close: '停止跟踪',
};

/** 状态留在页面级，重载或停止后行消失，也能撤销刚才的动作。 */
export function useTrackReviewActions(onChanged: () => Promise<void>) {
  const [busyTrack, setBusyTrack] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lastAction, setLastAction] = useState<{
    trackId: string; actionId: string; revision: number; label: string;
  } | null>(null);

  const run = async (track: TrackReviewTarget, decision: TrackReviewDecision, note?: string) => {
    setBusyTrack(track.track_id);
    setError(null);
    try {
      const result = await workbenchApi.reviewTrack(
        track, decision, decision === 'extend' ? REVIEW_DELAY_DAYS : undefined, note,
      );
      setLastAction({
        trackId: track.track_id, actionId: result.action_id, revision: result.revision,
        label: `${track.hypothesis_key} · ${DECISION_LABELS[decision]}`,
      });
      await onChanged();
      return true;
    } catch (exc) {
      setError(toApiErrorMessage(exc));
      return false;
    } finally {
      setBusyTrack(null);
    }
  };

  const undo = async () => {
    if (!lastAction) return;
    setBusyTrack(lastAction.trackId);
    setError(null);
    try {
      await workbenchApi.undoTrackReview(lastAction.trackId, lastAction.actionId, lastAction.revision);
      setLastAction(null);
      await onChanged();
    } catch (exc) {
      setError(toApiErrorMessage(exc));
    } finally {
      setBusyTrack(null);
    }
  };

  return { busyTrack, error, lastAction, run, undo, dismiss: () => setLastAction(null) };
}

