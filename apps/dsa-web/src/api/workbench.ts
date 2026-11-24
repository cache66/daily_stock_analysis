import apiClient from './index';

export type WorkbenchSectionStatus = 'ok' | 'pending' | 'limited' | 'missing';

export type WorkbenchTurnCondition = {
  key: string;
  label: string;
  value?: number | null;
  display: string;
  state: 'green' | 'yellow' | 'red' | null;
  state_label: string;
  target: string;
  note: string;
};

export type WorkbenchTurnSignal = {
  status: WorkbenchSectionStatus;
  verdict: 'confirmed' | 'emerging' | 'flushing' | null;
  verdict_label: string;
  advice: string;
  score?: number | null;
  green: number;
  yellow: number;
  red: number;
  missing: number;
  evidence: string;
  baseline: string;
  conditions: WorkbenchTurnCondition[];
  note?: string;
};

export type WorkbenchMarket = {
  status: WorkbenchSectionStatus;
  as_of?: string;
  universe?: number;
  median_ret20?: number;
  above_ma20_ratio?: number;
  evidence?: string;
  reason?: string;
  turn_signal?: WorkbenchTurnSignal;
};

export type WorkbenchMethodSummary = {
  id: string;
  name: string;
  enabled: boolean;
  question?: string;
  horizon?: string;
  confirm_rule?: string;
  invalid_rule?: string;
  default_daily: boolean;
  count: number;
  new_today: number;
  tracking: number;
  confirming: number;
  invalid: number;
  codes: string[];
};

export type WorkbenchIntersection = {
  id: string;
  name: string;
  methods: string[];
  rule: string;
  enabled: boolean;
  count: number;
  codes: string[];
};

export type WorkbenchSectorRow = {
  industry: string;
  limit_up: number;
  broken: number;
  board_change?: number | null;
  up?: number | null;
  down?: number | null;
  leader?: string | null;
  leader_change?: number | null;
};

export type WorkbenchReviewItem = {
  code: string;
  name: string;
  change_pct?: number | null;
  price?: number | null;
  limit_price?: number | null;
  seal_amount?: number | null;
  boards?: number | null;
  break_count?: number | null;
  first_seal?: string | null;
  limit_stat?: string | null;
  industry?: string | null;
};

export type WorkbenchMarketReview = {
  as_of: string;
  status: string;
  source?: string;
  reason?: string;
  generated_at?: string;
  summary: {
    limit_up?: number;
    broken?: number;
    limit_down?: number;
    seal_rate?: number | null;
    highest_boards?: number;
    seal_amount_total_yi?: number | null;
  };
  ladder: Array<{ boards: number; label: string; count: number; names: string[] }>;
  limit_up: WorkbenchReviewItem[];
  broken: WorkbenchReviewItem[];
  industry_limit_up: Array<{ industry: string; count: number; share: number }>;
  industry_broken: Array<{ industry: string; count: number; share: number }>;
  sectors: WorkbenchSectorRow[];
  limitations: string[];
};

export type WorkbenchBrokenRow = {
  code: string;
  name?: string | null;
  industry?: string | null;
  count: number;
  last_date?: string | null;
  last_break_count?: number | null;
  last_change_pct?: number | null;
  close_series: Array<number | null>;
  dates: string[];
  cum_change?: number | null;
  today_change_pct?: number | null;
  main_net?: number | null;
  main_ratio?: number | null;
  super_net?: number | null;
  big_net?: number | null;
  mid_net?: number | null;
  small_net?: number | null;
  main_net_5d?: number | null;
  main_ratio_5d?: number | null;
  fund_available?: boolean;
  tick?: WorkbenchTickFlow;
};

export type WorkbenchFollowupRow = {
  code: string;
  name?: string | null;
  industry?: string | null;
  break_date: string;
  break_count?: number | null;
  change_pct?: number | null;
  price?: number | null;
  limit_price?: number | null;
  amount?: number | null;
  turnover?: number | null;
  limit_stat?: string | null;
  base_close?: number | null;
  funds: {
    source?: string;
    main?: number | null;
    main_ratio?: number | null;
    super?: number | null;
    big?: number | null;
    mid?: number | null;
    small?: number | null;
    retail?: number | null;
    available?: boolean;
  };
  followup: {
    days: string[];
    t1_close?: number | null;
    t2_close?: number | null;
    latest_close?: number | null;
    t1_ret?: number | null;
    t2_ret?: number | null;
    /** 单日涨跌：T+1 相对炸板日收盘、T+2 相对 T+1 收盘（t1_ret/t2_ret 是累计） */
    t1_day_ret?: number | null;
    t2_day_ret?: number | null;
    latest_ret?: number | null;
    max_close?: number | null;
    recovered?: boolean;
    held?: boolean;
  };
  label: string;
  amount_ratio?: number | null;
  /** 近 10 个交易日触板天数（封板 + 炸板，同日只算 1 次） */
  touch10?: number;
  seal10?: number;
  break10?: number;
  seal_rate?: number | null;
  /** 炸板日所属行业的封板家数，≥7 视为板块过热 */
  industry_limit?: number;
  break_window?: {
    status?: string;
    method?: string;
    /** 炸板瞬间（首次跌破涨停价后 5 分钟）成交额占全天比例 */
    moment_ratio?: number | null;
    moment_amount?: number | null;
    /** 开板至收盘累计占比（旧口径，仅参考） */
    open_ratio?: number | null;
    open_amount?: number | null;
    break_time?: string;
    /** 炸板后的超大单/大单净额（仅当日分笔可得） */
    super_net?: number | null;
    big_net?: number | null;
    seal_time?: string;
  };
  score?: number;
  prob?: number;
  grade?: string;
  score_reasons?: string[];
  score_missing?: string[];
  tick?: WorkbenchTickFlow;
};

export type WorkbenchTouchWatch = {
  code: string;
  name?: string | null;
  industry?: string | null;
  touch: number;
  seal: number;
  break: number;
  seal_rate?: number | null;
  last_date?: string | null;
  last_kind?: string | null;
  /** 近 10 日均间隔（交易日）/ 距上次触板天数 / 下次窗口（负数=已过窗口） */
  avg_gap_days?: number | null;
  days_since_last?: number | null;
  next_window_in?: number | null;
  /** 太久没回来（超过 3 个平均间隔），不要再当「窗口内」看 */
  stale?: boolean;
};

export type WorkbenchFollowupGroup = {
  break_date: string;
  count: number;
  big_amount: number;
  rows: WorkbenchFollowupRow[];
};

export type WorkbenchBrokenFollowup = {
  schema?: number;
  as_of: string;
  days: number;
  dates?: string[];
  per_day?: number;
  status: string;
  reason?: string;
  generated_at?: string;
  source?: string;
  summary: {
    events?: number;
    groups?: number;
    supported?: number;
    dumped?: number;
    recovered?: number;
    pending?: number;
    labels?: Record<string, number>;
    grades?: Record<string, number>;
    repeat_touch?: number;
    first_touch?: number;
  };
  watchlist?: WorkbenchTouchWatch[];
  hot_industries?: { industry: string; count: number }[];
  groups: WorkbenchFollowupGroup[];
  limitations: string[];
};

export type WorkbenchTickBucket = {
  buy_trades: number;
  sell_trades: number;
  neutral_trades: number;
  buy_amount: number;
  sell_amount: number;
  net_amount: number;
};

export type WorkbenchTickFlow = {
  status: string;
  reason?: string;
  source?: string;
  total?: {
    trades: number;
    amount: number;
    buy_trades: number;
    sell_trades: number;
    neutral_trades: number;
    buy_amount?: number;
    sell_amount?: number;
  };
  buckets?: {
    super: WorkbenchTickBucket;
    big: WorkbenchTickBucket;
    mid: WorkbenchTickBucket;
    small: WorkbenchTickBucket;
  };
  main_net?: number;
  limitations?: string[];
};

export type WorkbenchBrokenTracking = {
  as_of: string;
  days: number;
  dates?: string[];
  status: string;
  source?: string;
  reason?: string;
  summary: {
    stocks?: number;
    shown?: number;
    broken_today?: number;
    fund_covered?: number;
    main_inflow_today?: number;
    main_inflow_5d?: number;
  };
  rows: WorkbenchBrokenRow[];
  limitations: string[];
};

export type WorkbenchNews = {
  status: string;
  reason?: string;
  generated_at?: string;
  sources?: Record<string, number>;
  failures?: string[];
  total?: number;
  /** 采集器存的全量条数（过滤前） */
  raw_total?: number;
  /** 过滤噪音后实际返回的条数 */
  shown?: number;
  /** 各类别条数（含 noise） */
  by_category?: Record<string, number>;
  /** 被过滤器丢掉的条数（回购/增持/人事/会晤…） */
  noise_dropped?: number;
  quality_error?: string | null;
  items: Array<{
    source: string;
    source_label?: string;
    title: string;
    summary?: string;
    url?: string;
    published_at?: string;
    published_date?: string;
    category?: 'policy' | 'industry' | 'market' | 'company' | 'other' | 'noise';
    why?: string | null;
    stocks?: string[];
  }>;
};

export type WorkbenchSourceHealth = {
  status: string;
  reason?: string;
  generated_at?: string;
  ok?: number;
  total?: number;
  degraded?: string[];
  core_down?: string[];
  core_groups?: Array<{ key: string; name: string; ok: boolean; available?: string[]; members?: string[] }>;
  probes?: Array<{
    key: string;
    name: string;
    channel: string;
    tier: string;
    status: string;
    rows?: number | null;
    elapsed?: number;
    error?: string | null;
  }>;
};

export type WorkbenchLhb = {
  status: string;
  reason?: string;
  generated_at?: string;
  window?: number;
  coverage?: { events?: number; seats?: number; buy_seats?: number; label_ready?: number };
  leaderboard?: Array<{
    agency: string;
    samples: number;
    win_rate: number;
    mean_premium: number;
    payoff: number;
    last_date?: string;
    institution?: boolean;
    score: number;
  }>;
  today?: Array<{
    code: string;
    name?: string | null;
    reason?: string | null;
    net_buy?: number | null;
    change_pct?: number | null;
    /** 主买席位（该股净买入最大的席位） */
    main_seat?: string | null;
    main_seat_samples?: number | null;
    main_seat_win_rate?: number | null;
    seat_count?: number;
    seats?: Array<{ seat: string; net_buy?: number | null; samples?: number | null; win_rate?: number | null }>;
  }>;
  /** 席位视角：今天这个席位买了哪几只、净买入合计 */
  seat_view?: Array<{
    seat: string;
    samples?: number | null;
    win_rate?: number | null;
    mean_premium?: number | null;
    score?: number | null;
    institution?: boolean;
    net_buy_total?: number;
    stock_count?: number;
    stocks: Array<{
      code: string;
      name?: string | null;
      net_buy?: number | null;
      change_pct?: number | null;
      reason?: string | null;
    }>;
  }>;
  limitations?: string[];
};

export type WorkbenchLedgerRow = {
  label: string;
  bucket?: string | null;
  n: number;
  matured: number;
  ret1?: number | null;
  ret3?: number | null;
  ret3_win?: number | null;
  cold_ret3?: number | null;
  warm_ret3?: number | null;
  /** 明细：具体哪几只、哪天进的、后来多少 */
  details?: Array<{
    code: string;
    name?: string;
    signal_date?: string | null;
    entry_close?: number | null;
    ret1?: number | null;
    ret3?: number | null;
    ret5?: number | null;
    matured?: boolean;
    quality?: string | null;
  }>;
  details_total?: number;
};

export type WorkbenchReviewLedger = {
  status: string;
  reason?: string;
  as_of?: string;
  window?: number;
  coverage?: {
    samples?: number;
    replay_samples?: number;
    sources?: number;
    matured?: number;
    replay_matured?: number;
    cold_days?: number;
  };
  forward?: WorkbenchLedgerRow[];
  replay?: WorkbenchLedgerRow[];
  generated_from?: string;
};

export type WorkbenchResearchObserveRow = {
  code?: string | null;
  name?: string | null;
  status?: string | null;
  event_date?: string | null;
  entry_date?: string | null;
  quality?: string | null;
  limitation?: string | null;
  /** 已降频（quiescent）的案在卡片里置顶 */
  pinned?: boolean;
  /** 外部关注度（千股千评，只作参照） */
  attention?: number | null;
  inst_participation?: number | null;
  ret1_pct?: number | null;
  ret5_pct?: number | null;
  ret20_pct?: number | null;
  max_drawdown_pct?: number | null;
  days_since_event?: number | null;
  last_date?: string | null;
  prev_as_of?: string | null;
  prev_ret5_pct?: number | null;
  delta_ret5_pct?: number | null;
  delta_ret20_pct?: number | null;
};

export type WorkbenchResearchObserve = {
  status: string;
  reason?: string;
  as_of?: string | null;
  previous_as_of?: string | null;
  candidates?: number | null;
  observed?: number | null;
  skipped_already_observed?: number | null;
  by_quality?: Record<string, number>;
  matured?: number;
  changed?: number;
  total?: number;
  rows?: WorkbenchResearchObserveRow[];
  waiting?: Array<{
    track_id: string;
    code: string;
    name?: string;
    hypothesis_key: string;
    due?: string | null;
    event_ref?: string | null;
    invalidation?: string | null;
    /** 案级字段（§8.6：一只股票一案） */
    case_id?: number | null;
    market?: string;
    samples?: number;
  }>;
  limitation?: string;
  /** 已降频（周查）案总数 */
  quiescent_total?: number;
  /** 到期未复核聚合（§6.2：案数 + 最老到期日；方法级未登记） */
  overdue_summary?: {
    cases?: number;
    oldest_due?: string | null;
    /** pending（发现后还没确认要不要跟）单独计数，不计入逾期 */
    pending_due?: number;
    methods?: number | null;
    note?: string;
  };
  /** B3 外部能力：千股千评关注度（默认关闭） */
  external_comment?: {
    status: string;
    reason?: string;
    trade_date?: string | null;
    quality?: string | null;
    source?: string | null;
    generated_at?: string | null;
    limitation?: string | null;
  };
};

export type WorkbenchHome = {
  as_of: string;
  /** 复盘（涨停/炸板）所用交易日；日线未同步完时与 as_of 不同 */
  review_as_of?: string;
  data_coverage?: { date?: string | null; bars?: number; peak?: number; ratio?: number };
  /** 后端缓存标记：true 表示直接返回了缓存结果（进程内 5 分钟 / 磁盘 30 分钟） */
  cached?: boolean;
  generated_at?: string;
  cache_ttl_seconds?: number;
  market: WorkbenchMarket;
  sections: {
    market_review: WorkbenchMarketReview;
    broken_followup?: WorkbenchBrokenFollowup;
    news?: WorkbenchNews;
    source_health?: WorkbenchSourceHealth;
    lhb?: WorkbenchLhb;
    review_ledger?: WorkbenchReviewLedger;
    research_observe?: WorkbenchResearchObserve;
  trigger_scan?: WorkbenchTriggerScan;
    /** §5.1 步骤回执：失败/缺失会同时进 limitations */
    receipts?: {
      date?: string;
      has_receipts?: boolean;
      missing_steps?: string[];
      failed?: Array<{
        step: string;
        status: string;
        exit_code?: number | null;
        blocked_by?: string[];
        artifacts_missing?: string[];
      }>;
    };
    sector_moves?: Array<{ name: string; hits: number; share: number }>;
    yesterday_strong?: {
      status: string;
      prev_date?: string;
      today?: string;
      cohort?: number;
      continued?: number;
      weakened?: number;
      flat?: number;
      rows?: Array<{ code: string; prev_ret: number; today_ret: number }>;
      limitation?: string;
      reason?: string;
    };
    shortline: WorkbenchMethodSummary[];
    longterm_changes: {
      status: string;
      reason?: string;
      count?: number;
      limitation?: string;
      rows: Array<{
        code: string;
        name?: string | null;
        industry?: string | null;
        hypothesis_key: string;
        hypothesis: string;
        evidence_status?: string;
        earnings?: {
          status?: string;
          report_period?: string;
          ann_date?: string | null;
          revenue_yoy?: number | null;
          profit_yoy?: number | null;
          roe?: number | null;
          reason?: string;
        };
        institution?: {
          status?: string;
          report_period?: string;
          fund_count?: number | null;
          inst_ratio?: number | null;
          inst_chg_pct?: number | null;
          reason?: string;
        };
        holders?: { status?: string; holder_asof?: string; drop_periods?: number | null; reason?: string };
      }>;
    };
    todos: Array<{
      type: string;
      track_id?: string;
      code: string;
      hypothesis_key: string;
      due?: string | null;
      status: string;
      invalidation?: string | null;
      overdue_days?: number | null;
      overdue_count?: number;
      pinned?: boolean;
      /** pending：发现后还没确认要不要跟，不算逾期 */
      pending_decision?: boolean;
      /** 案级字段（§8.6：一只股票一案） */
      case_id?: number | null;
      market?: string;
      name?: string;
      samples?: number;
    }>;
  };
  intersections: WorkbenchIntersection[];
  limitations: string[];
};

export type WorkbenchCandidate = {
  code: string;
  name?: string;
  industry?: string;
  close?: number | null;
  chg_today?: number | null;
  ret20?: number;
  excess20_pp?: number;
  dist_ma20?: number;
  drawdown_high120?: number;
  vol_ratio?: number | null;
  stop?: number;
  stop_pct?: number;
  why?: string[];
  source_signal?: string;
  holder_stat_date?: string;
};

export type WorkbenchMethodDetail = {
  as_of: string;
  method: {
    id: string;
    name: string;
    question: string;
    horizon: string;
    confirm_rule: string;
    invalid_rule: string;
    producer?: string;
  };
  excluded_industries: string[];
  count: number;
  new_today: number;
  tracking: number;
  confirming: string[];
  invalid: string[];
  candidates: WorkbenchCandidate[];
};

export type WorkbenchCardSection = {
  status: WorkbenchSectionStatus;
  source?: string;
  as_of?: string;
  reason?: string;
  report_period?: string;
  ann_date?: string | null;
  holder_asof?: string;
  available_rule?: string;
  data?: Record<string, unknown>;
};

export type WorkbenchTriggerScan = {
  status: string;
  reason?: string;
  as_of?: string | null;
  origin?: string;
  /** 没有当日快照、退到最近一份时置 true（不当今日信号） */
  stale?: boolean;
  scanned?: number | null;
  stale_skipped?: number | null;
  severe_line_pct?: number | null;
  counts?: Record<string, number>;
  extreme_counts?: Record<string, number>;
  /** 超跌两类过滤用的流通市值快照日期（null = 没有快照，两类整体跳过） */
  market_cap_as_of?: string | null;
  items?: Record<string, WorkbenchTriggerItem[]>;
  confirm?: WorkbenchBreakoutConfirm;
  limitations?: string[];
};

export type WorkbenchBreakoutConfirm = {
  status: string;
  reason?: string;
  as_of?: string | null;
  prev_scan_date?: string | null;
  candidates?: number | null;
  counts?: Record<string, number>;
  confirmed?: Array<{ code: string; name?: string | null; chg_pct?: number; volume_ratio?: number | null; lhb_net_wan?: number }>;
  limitations?: string[];
};

export type WorkbenchTriggerItem = {
  code: string;
  name?: string;
  board: string;
  close?: number | null;
  trigger?: string;
  severity?: string;
  drawdown_pct?: number;
  days_since_peak?: number;
  /** crash_stall：起涨幅度 / 峰后跌幅 / 下跌天数 / 止跌日涨跌 / 规模与换手 */
  run_up_pct?: number;
  drop_pct?: number;
  drop_days?: number;
  peak_age_days?: number;
  stall_pct?: number;
  stall_body_pct?: number | null;
  stall_amplitude_pct?: number;
  nmc_yi?: number;
  turn20_pct?: number;
  /** slide_stall：20 日涨跌 / 20 日里上涨天数 */
  chg20_pct?: number;
  up_days20?: number;
  /** 龙虎榜交叉：近 10 日榜单净买 / 机构专用净买 / 上榜次数，cross 非空表示「超跌 × 资金」 */
  lhb_net_wan?: number;
  lhb_inst_wan?: number;
  lhb_days?: number;
  lhb_last_date?: string | null;
  cross?: string;
  stall_days?: number;
  range_pct?: number;
  volume_ratio?: number;
  chg_pct?: number;
  quality?: string;
  amt20_wan?: number | null;
};

export type WorkbenchTrack = {
  track_id: string;
  hypothesis_key: string;
  title: string;
  status: string;
  horizon: string;
  business_layer: string;
  hypothesis: string;
  invalidation: string;
  next_review_at?: string | null;
  events: Array<{ event_type: string; source_type?: string | null; summary?: string | null; observed_at?: string | null }>;
};

export type WorkbenchProfile = {
  code: string;
  as_of: string;
  sections: Record<string, WorkbenchCardSection>;
  limitations: string[];
  tracks: WorkbenchTrack[];
};

export type WorkbenchBar = {
  date: string;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  volume: number | null;
};

export type WorkbenchKline = {
  code: string;
  period: 'daily' | 'weekly' | 'monthly';
  as_of: string | null;
  adjusted: string;
  bars: WorkbenchBar[];
  limitation: string;
};

export const workbenchApi = {
  async getHome(date?: string, refresh?: boolean): Promise<WorkbenchHome> {
    const { data } = await apiClient.get<WorkbenchHome>('/api/v1/workbench/home', {
      params: { ...(date ? { date } : {}), ...(refresh ? { refresh: true } : {}) },
    });
    return data;
  },

  async caseAction(
    caseId: number,
    action: 'track' | 'close' | 'snooze' | 'quiescent',
    days = 7,
    note?: string,
  ): Promise<{ ok: boolean; action_id: string; applied: number; failures: string[] }> {
    const { data } = await apiClient.post(`/api/v1/workbench/cases/${caseId}/action`, {
      action,
      days,
      ...(note ? { note } : {}),
    });
    return data;
  },

  async caseUndo(
    caseId: number,
    actionId: string,
  ): Promise<{ ok: boolean; reverted: number }> {
    const { data } = await apiClient.post(`/api/v1/workbench/cases/${caseId}/undo`, {
      action_id: actionId,
    });
    return data;
  },

  async getReview(date?: string, refresh?: boolean): Promise<WorkbenchMarketReview> {
    const { data } = await apiClient.get<WorkbenchMarketReview>('/api/v1/workbench/review', {
      params: { ...(date ? { date } : {}), ...(refresh ? { refresh: true } : {}) },
    });
    return data;
  },

  async getMethods(date?: string): Promise<{ as_of: string; methods: WorkbenchMethodSummary[]; intersections: WorkbenchIntersection[]; limitations: string[] }> {
    const { data } = await apiClient.get('/api/v1/workbench/methods', {
      params: date ? { date } : undefined,
    });
    return data;
  },

  async getMethod(methodId: string, date?: string): Promise<WorkbenchMethodDetail> {
    const { data } = await apiClient.get<WorkbenchMethodDetail>(`/api/v1/workbench/method/${methodId}`, {
      params: date ? { date } : undefined,
    });
    return data;
  },

  async getProfile(code: string, asOf?: string): Promise<WorkbenchProfile> {
    const { data } = await apiClient.get<WorkbenchProfile>(`/api/v1/workbench/profile/${code}`, {
      params: asOf ? { as_of: asOf } : undefined,
    });
    return data;
  },

  async getKline(
    code: string,
    period: 'daily' | 'weekly' | 'monthly' = 'daily',
    limit = 120,
    asOf?: string,
  ): Promise<WorkbenchKline> {
    // as_of 必须与首页/方法使用同一截止日，否则历史视角会读到之后的行情
    const { data } = await apiClient.get<WorkbenchKline>(`/api/v1/workbench/kline/${code}`, {
      params: { period, limit, ...(asOf ? { as_of: asOf } : {}) },
    });
    return data;
  },
};
