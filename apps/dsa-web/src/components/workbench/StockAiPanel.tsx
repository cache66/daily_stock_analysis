import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { FileText, RefreshCw, Sparkles } from 'lucide-react';
import { Badge, Card, InlineAlert } from '../common';
import { ReportMarkdownDrawer } from '../report/ReportMarkdownDrawer';
import { analysisApi, DuplicateTaskError } from '../../api/analysis';
import { historyApi } from '../../api/history';
import type { AnalyzeAsyncResponse, AnalysisReport } from '../../types/analysis';
import { formatDateTime } from '../../utils/format';
import { normalizeStockCode } from '../../utils/stockCode';

function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return String(error);
}

function extractTaskId(response: AnalyzeAsyncResponse): string | null {
  if ('taskId' in response && response.taskId) return response.taskId;
  if ('accepted' in response) return response.accepted?.[0]?.taskId ?? null;
  return null;
}

function scoreTone(score: number): string {
  if (score >= 65) return 'text-rose-500';
  if (score >= 45) return 'text-amber-500';
  return 'text-emerald-500';
}

interface StockAiPanelProps {
  code: string;
  stockName?: string;
}

export const StockAiPanel: React.FC<StockAiPanelProps> = ({ code, stockName }) => {
  const normalizedCode = normalizeStockCode(code);
  const [report, setReport] = useState<AnalysisReport | null>(null);
  const [loadingLatest, setLoadingLatest] = useState(true);
  const [analyzing, setAnalyzing] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [statusMessage, setStatusMessage] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const pollTimerRef = useRef<number | null>(null);
  const pollSeqRef = useRef(0);

  const stopPolling = useCallback(() => {
    pollSeqRef.current += 1;
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const fetchLatestReport = useCallback(async (): Promise<AnalysisReport | null> => {
    try {
      const list = await historyApi.getList({ stockCode: normalizedCode, page: 1, limit: 1 });
      const first = list.items?.[0];
      if (!first) return null;
      return await historyApi.getDetail(first.id);
    } catch {
      return null;
    }
  }, [normalizedCode]);

  useEffect(() => {
    let active = true;
    void fetchLatestReport()
      .then((latest) => {
        if (active) setReport(latest);
      })
      .finally(() => {
        if (active) setLoadingLatest(false);
      });

    return () => {
      active = false;
      stopPolling();
    };
  }, [fetchLatestReport, stopPolling]);

  const startAnalysis = async () => {
    stopPolling();
    setError(null);
    setProgress(null);
    setAnalyzing(true);
    setStatusMessage('提交分析任务…');
    const sequence = pollSeqRef.current;

    const pollTask = async (taskId: string): Promise<void> => {
      let attempts = 0;
      const tick = async () => {
        if (sequence !== pollSeqRef.current) return;
        attempts += 1;
        try {
          const status = await analysisApi.getStatus(taskId);
          if (sequence !== pollSeqRef.current) return;

          if (status.status === 'pending' || status.status === 'processing' || status.status === 'cancel_requested') {
            setStatusMessage(status.status === 'pending' ? '排队中…' : 'AI 分析中…');
            if (typeof status.progress === 'number') setProgress(status.progress);
            if (attempts >= 180) {
              setError('AI 分析超时，请稍后在历史分析记录中查看结果。');
              setAnalyzing(false);
              return;
            }
            pollTimerRef.current = window.setTimeout(() => void tick(), 2000);
            return;
          }

          if (status.status === 'completed') {
            const completedReport = status.result?.report ?? null;
            if (completedReport) {
              setReport(completedReport);
            } else {
              const latest = await fetchLatestReport();
              if (latest) setReport(latest);
            }
            setProgress(100);
            setStatusMessage('分析完成');
            setAnalyzing(false);
            return;
          }

          setError(status.error || 'AI 分析失败');
          setAnalyzing(false);
        } catch (exc) {
          if (sequence !== pollSeqRef.current) return;
          setError(errorMessage(exc));
          setAnalyzing(false);
        }
      };

      pollTimerRef.current = window.setTimeout(() => void tick(), 800);
    };

    try {
      const response = await analysisApi.analyzeAsync({
        stockCode: normalizedCode,
        stockName,
        reportType: 'detailed',
        forceRefresh: true,
        originalQuery: normalizedCode,
        selectionSource: 'manual',
        notify: false,
      });
      if (sequence !== pollSeqRef.current) return;

      const taskId = extractTaskId(response);
      if (!taskId) {
        setError('分析任务已提交，但未返回任务 ID');
        setAnalyzing(false);
        return;
      }
      setStatusMessage('排队中…');
      await pollTask(taskId);
    } catch (exc) {
      if (sequence !== pollSeqRef.current) return;
      if (exc instanceof DuplicateTaskError) {
        setStatusMessage('已有分析任务进行中，继续跟踪进度…');
        await pollTask(exc.existingTaskId);
        return;
      }
      setError(errorMessage(exc));
      setAnalyzing(false);
    }
  };

  const summary = report?.summary;
  const strategy = report?.strategy;
  const recordId = report?.meta.id;
  const strategyItems = strategy
    ? [
        { label: '理想买点', value: strategy.idealBuy },
        { label: '次选买点', value: strategy.secondaryBuy },
        { label: '止损位', value: strategy.stopLoss },
        { label: '止盈位', value: strategy.takeProfit },
      ].filter((item): item is { label: string; value: string } => Boolean(item.value))
    : [];

  return (
    <Card className="flex min-h-[420px] flex-col">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <Sparkles className="h-4 w-4" />
            </span>
            <h3 className="text-base font-semibold text-foreground">AI 分析</h3>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">结合行情与公开信息的个股研判</p>
        </div>
        <button
          type="button"
          onClick={() => void startAnalysis()}
          disabled={analyzing || loadingLatest}
          className="inline-flex shrink-0 items-center gap-1 rounded-md border border-input px-2.5 py-1.5 text-xs text-foreground transition-colors hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
        >
          {analyzing ? (
            <RefreshCw className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Sparkles className="h-3.5 w-3.5" />
          )}
          {analyzing ? '分析中…' : report ? '重新分析' : '生成分析'}
        </button>
      </div>

      <div className="mt-4 flex-1 space-y-3">
        {analyzing ? (
          <div className="rounded-lg border border-primary/20 bg-primary/5 p-3">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-foreground">{statusMessage || 'AI 分析中…'}</span>
              {progress !== null ? <span className="text-muted-foreground">{Math.round(progress)}%</span> : null}
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted">
              <div
                className="h-full rounded-full bg-primary transition-all duration-500"
                style={{ width: `${progress !== null ? Math.min(100, Math.max(4, progress)) : 18}%` }}
              />
            </div>
            <p className="mt-2 text-[11px] leading-5 text-muted-foreground">
              分析在后台运行，可以先继续查看 K 线和资料。
            </p>
          </div>
        ) : null}

        {error ? <InlineAlert variant="danger" title="AI 分析失败" message={error} /> : null}

        {loadingLatest && !report ? (
          <div className="flex h-48 items-center justify-center text-sm text-muted-foreground">
            加载最近一次 AI 分析…
          </div>
        ) : null}

        {!loadingLatest && !report && !analyzing ? (
          <div className="flex h-48 flex-col items-center justify-center rounded-lg border border-dashed border-border px-4 text-center">
            <p className="text-sm font-medium text-foreground">还没有 AI 分析报告</p>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              点击右上角「生成分析」，完成后在这里展示摘要、操作建议和关键点位。
            </p>
          </div>
        ) : null}

        {report && summary ? (
          <>
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span>{formatDateTime(report.meta.createdAt)}</span>
              {report.meta.modelUsed ? <Badge variant="default">{report.meta.modelUsed}</Badge> : null}
              {summary.actionLabel ? <Badge variant="info">{summary.actionLabel}</Badge> : null}
            </div>

            <div className="rounded-lg border border-border/70 bg-muted/25 p-3">
              <div className="flex items-end justify-between gap-3">
                <div>
                  <p className="text-[11px] text-muted-foreground">情绪得分</p>
                  <p className={`text-2xl font-semibold leading-none ${scoreTone(summary.sentimentScore)}`}>
                    {Math.round(summary.sentimentScore)}
                    <span className="ml-1 text-xs font-normal text-muted-foreground">/ 100</span>
                  </p>
                </div>
                <span className="text-right text-xs text-muted-foreground">
                  {summary.sentimentLabel || summary.trendPrediction}
                </span>
              </div>
              <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted">
                <div
                  className={`h-full rounded-full ${summary.sentimentScore >= 65 ? 'bg-rose-500' : summary.sentimentScore >= 45 ? 'bg-amber-500' : 'bg-emerald-500'}`}
                  style={{ width: `${Math.min(100, Math.max(0, summary.sentimentScore))}%` }}
                />
              </div>
            </div>

            {summary.operationAdvice ? (
              <div>
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-muted-foreground">操作建议</p>
                <p className="mt-1 whitespace-pre-wrap text-sm leading-6 text-foreground">{summary.operationAdvice}</p>
              </div>
            ) : null}

            {summary.trendPrediction ? (
              <div>
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-muted-foreground">趋势判断</p>
                <p className="mt-1 whitespace-pre-wrap text-sm leading-6 text-foreground">{summary.trendPrediction}</p>
              </div>
            ) : null}

            {summary.analysisSummary ? (
              <div>
                <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-muted-foreground">核心结论</p>
                <p className="mt-1 max-h-56 overflow-y-auto whitespace-pre-wrap pr-1 text-sm leading-6 text-foreground">
                  {summary.analysisSummary}
                </p>
              </div>
            ) : null}

            {strategyItems.length > 0 ? (
              <div className="grid grid-cols-2 gap-2">
                {strategyItems.map((item) => (
                  <div key={item.label} className="rounded-md border border-border/70 px-2.5 py-2">
                    <p className="text-[11px] text-muted-foreground">{item.label}</p>
                    <p className="mt-0.5 text-sm font-medium text-foreground">{item.value}</p>
                  </div>
                ))}
              </div>
            ) : null}

            {recordId ? (
              <button
                type="button"
                onClick={() => setDrawerOpen(true)}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-md border border-input px-3 py-2 text-sm text-foreground transition-colors hover:bg-accent"
              >
                <FileText className="h-4 w-4" />
                查看完整报告
              </button>
            ) : null}
          </>
        ) : null}
      </div>

      <p className="mt-3 border-t border-border/60 pt-2 text-[11px] leading-4 text-muted-foreground">
        AI 分析仅供研究参考，不构成投资建议。
      </p>

      {drawerOpen && recordId ? (
        <ReportMarkdownDrawer
          recordId={recordId}
          stockName={report?.meta.stockName || stockName || normalizedCode}
          stockCode={report?.meta.stockCode || normalizedCode}
          reportLanguage={report?.meta.reportLanguage}
          onClose={() => setDrawerOpen(false)}
        />
      ) : null}
    </Card>
  );
};
