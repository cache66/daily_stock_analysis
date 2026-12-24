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
  /** 与上一交易日的关键市场宽度对比（只展示，不参与判定；MA20 两侧同口径） */
  deltas?: {
    prev_date?: string | null;
    items?: Record<string, { now: number; prev: number }>;
  } | null;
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

export type WorkbenchLimitUpInitiative = {
  /** 主动性 0-100（封板时间 / 5 日量比 / 成交额占流通市值 / 首板 加权） */
  score?: number | null;
  boards?: number | null;
  first_board?: boolean;
  seal_time?: string | null;
  /** 开盘后第几分钟封板（09:25 集合竞价记 0） */
  seal_minutes?: number | null;
  /** 当日成交额 ÷ 前 5 个交易日均额 */
  amount_ratio?: number | null;
  /** 成交额 ÷ 流通市值（小数，0.15 = 15%） */
  amount_to_float?: number | null;
  missing?: string[];
  reasons?: string[];
};

/** ⑧ 强势票：近 5 日涨得最好的票（价格事实，不预测） */
export type WorkbenchStrongRow = {
  code: string;
  name?: string;
  close?: number | null;
  pct_today?: number | null;
  ret3?: number | null;
  ret5: number;
  ret20?: number | null;
  amount?: number | null;
  volume_ratio?: number | null;
  up_days_5?: number;
  /** 收盘价 ÷ 近 20 日最高价 - 1，越接近 0 越贴高点 */
  gap_to_high20?: number | null;
  /** 起步 / 刚突破 / 中段 / 高位 */
  stage?: string;
  /** 当日 涨停 / 炸板 */
  tag?: string | null;
  is_limit_up?: boolean;
  hot_board?: string | null;
  hot_rank?: number | null;
  hot_keyword?: string | null;
  /** 近 30 个交易日 OHLC，[open, high, low, close] */
  spark_bars?: Array<[number, number, number, number]>;
};

export type WorkbenchStrongWatch = {
  status: string;
  reason?: string;
  as_of?: string;
  stale?: boolean;
  generated_at?: string;
  /** 观察名单：20 日涨幅 < 45% 且没明显回落 */
  rows: WorkbenchStrongRow[];
  /** 领涨参照：20 日已涨超 45% 或从高点回落超 8%，只看不追 */
  leader_rows: WorkbenchStrongRow[];
  coverage?: {
    scanned?: number;
    candidates?: number;
    picked?: number;
    leader_picked?: number;
    with_hot_tag?: number;
    with_limit_up?: number;
  };
  limitations?: string[];
};

export type WorkbenchSectorWindow = {
  days: number;
  expected_days?: number;
  strong_days: number;
  strong_ratio?: number;
  high_days?: number;
  limit_up_days?: number;
  limit_up_total?: number;
  inflow_days?: number;
  inflow_total_yi?: number | null;
  new_high_days?: number;
  outperform_days?: number;
  down_days?: number;
  anti_drop_days?: number;
  return_pct?: number | null;
  snapshot_days?: number;
  appear_days?: number;
  active_days?: number;
  heat_total?: number;
  last_heat?: number;
};

export type WorkbenchSectorEarnings = {
  report_date?: string | null;
  revenue_yoy?: number | null;
  profit_yoy?: number | null;
  roe?: number | null;
  gross_margin?: number | null;
  tag?: string;
};

export type WorkbenchSectorKlineBar = [number, number, number, number];

export type WorkbenchSectorStock = {
  code?: string | null;
  name?: string | null;
  days?: number;
  change_pct?: number | null;
  rank?: number | null;
  best_rank?: number | null;
  heat?: number | null;
  hot_days?: number | null;
  boards?: number | null;
  limit_stat?: string | null;
  elastic?: boolean;
  ret3?: number | null;
  ret5?: number | null;
  ret10?: number | null;
  ret20?: number | null;
  latest_date?: string | null;
  earnings?: WorkbenchSectorEarnings | null;
  tags?: string[];
  strength_score?: number;
};

export type WorkbenchSectorDetailStock = WorkbenchSectorStock & {
  close?: number | null;
  kline?: WorkbenchSectorKlineBar[];
  limit_up_days?: number;
  latest_limit_date?: string | null;
};

export type WorkbenchSectorDetail = {
  status: string;
  reason?: string;
  schema?: number;
  kind: 'industry' | 'concept';
  name: string;
  as_of?: string;
  board?: {
    name?: string;
    status?: string;
    persistence_score?: number;
    watch_labels?: string[];
    latest?: Record<string, unknown>;
    latest_date?: string;
    windows?: Record<string, WorkbenchSectorWindow>;
    trajectory?: unknown[];
    catalysts?: string[];
    stock_count?: number;
    candidate_count?: number;
  };
  candidate_count?: number;
  stock_count?: number;
  stocks?: WorkbenchSectorDetailStock[];
  limitations?: string[];
};

export type WorkbenchSectorIndustryRow = {
  name: string;
  status: string;
  persistence_score: number;
  watch_labels?: string[];
  latest?: {
    date?: string;
    change_pct?: number | null;
    up?: number | null;
    down?: number | null;
    leader?: string | null;
    leader_change?: number | null;
    limit_up?: number;
    broken?: number;
    net_yi?: number | null;
    amount_yi?: number | null;
    new_high?: boolean | null;
    points?: number;
    is_strong?: boolean;
  };
  latest_date?: string;
  windows: Record<string, WorkbenchSectorWindow>;
  trajectory?: Array<{
    date: string;
    points?: number;
    is_strong?: boolean;
    change_pct?: number | null;
    limit_up?: number;
    net_yi?: number | null;
    new_high?: boolean | null;
  }>;
  limit_up_stocks?: WorkbenchSectorStock[];
  stock_count?: number;
  catalysts?: string[];
};

export type WorkbenchSectorConceptRow = {
  name: string;
  status: string;
  persistence_score: number;
  watch_labels?: string[];
  latest?: { date?: string; heat?: number; active?: boolean; strong?: boolean };
  windows: Record<string, WorkbenchSectorWindow>;
  trajectory?: Array<{ date: string; heat?: number; active?: boolean; strong?: boolean }>;
  stocks?: WorkbenchSectorStock[];
  candidate_count?: number;
  stock_count?: number;
  catalysts?: string[];
};

export type WorkbenchSectorPersistence = {
  status: string;
  reason?: string;
  as_of?: string;
  stale?: boolean;
  generated_at?: string;
  window_days?: number[];
  watch_sectors?: Array<{
    key: string;
    label: string;
    industries?: Array<{ name: string; status: string; persistence_score: number }>;
    concepts?: Array<{ name: string; status: string; persistence_score: number }>;
  }>;
  industries?: WorkbenchSectorIndustryRow[];
  concepts?: WorkbenchSectorConceptRow[];
  limitations?: string[];
  methodology?: string;
};

export type WorkbenchFocusRow = {
  code: string;
  name: string;
  change_pct?: number | null;
  score: number;
  reasons: string[];
  tags?: string[];
  hot_rank?: number | null;
  up_rank?: number | null;
  rank_jump?: number | null;
  net_buy?: number | null;
  in_hot?: boolean;
  in_lhb?: boolean;
  in_limit_up?: boolean;
  /** 结构是否确认（20 日超额为正 且 站上 MA20） */
  in_structure?: boolean;
  /** 超额为正但 MA20 缺失：结构未确认，且不计结构分 */
  structure_missing_ma20?: boolean;
  /** 结构指标状态：confirmed / below_ma20 / underperform / missing_ma20 / missing */
  structure_state?: 'confirmed' | 'below_ma20' | 'underperform' | 'missing_ma20' | 'missing';
  /** 20 日超额（百分点）与相对 MA20 偏离 */
  excess20_pp?: number | null;
  dist_ma20?: number | null;
};

export type CatalystEvent = {
  event_id: string;
  title: string;
  url: string | null;
  source: string;
  published_at: string;
  first_seen_at: string;
  occurred_at?: string | null;
  evidence_level: 'official' | 'reply' | 'media';
  fact_status: 'replied' | 'announced' | 'reported' | 'unverified';
  relation: 'direct' | 'mention' | 'sector';
  counter: boolean;
  risk_context?: string | null;
  timings: Array<'before' | 'old' | 'after' | 'during' | 'uncertain' | 'background'>;
};

export type CatalystStock = {
  code: string;
  name: string;
  tags: string[];
  group: string;
  mode: 'ai' | 'rules';
  driver_type: 'company' | 'industry' | 'policy' | 'sector' | 'unknown';
  unknown_reason?: string;
  primary_event_id: string | null;
  secondary_event_ids: string[];
  counter_event_ids: string[];
  post_hoc_event_ids: string[];
  events: CatalystEvent[];
  follow: Array<{ day: string; offset: number; event_ids: string[] }>;
  positive_catalysts?: Array<{
    event_id?: string;
    event_label?: string;
    catalyst_stage?: string | null;
    title?: string;
    analysis?: string;
    date?: string;
  }>;
  window_missing?: boolean;
  windows: Array<{
    kind: string;
    start: string;
    end: string;
    first_seal?: string | null;
    change_pct?: number | null;
    history_limited: boolean;
    candidate_event_ids: string[];
  }>;
};

export type StockCatalystReview = {
  as_of: string;
  coverage: {
    total: number;
    limit_up: number;
    ai_total: number;
    ai_matched: number;
    ai_skipped: number;
    with_primary: number;
    with_official: number;
    only_later: number;
    without_evidence: number;
    news_checked: number;
    errors: string[];
  };
  rows: CatalystStock[];
};

export type WorkbenchShortlist = {
  as_of: string;
  mode: 'ai' | 'rules';
  candidate_count: number;
  rows: Array<{
    code: string;
    name: string;
    sources: Array<'focus_pool' | 'strategy_picks' | 'strong_watch'>;
    evidence: string[];
    risks: string[];
  }>;
};

export type WorkbenchFocusPool = {
  status: string;
  reason?: string;
  stale?: boolean;
  as_of?: string;
  generated_at?: string;
  rows?: WorkbenchFocusRow[];
  truncated?: number;
  coverage?: { hot?: number; lhb?: number; limit_up?: number; structure?: number; scored?: number };
  /** 缺失的数据维度（lhb / limit_up / structure）：非空时 status=degraded */
  degraded?: string[];
  main_concepts?: string[];
  limitations?: string[];
};

export type WorkbenchCompanyBusiness = {
  main_business?: string;
  products?: string[];
  top_products?: Array<{ name: string; ratio: number }>;
  product_report_date?: string | null;
  domestic_ratio?: number | null;
  overseas_ratio?: number | null;
  report_date?: string | null;
  updated_at?: string;
  main_updated_at?: string | null;
  segments_updated_at?: string | null;
  status?: string;
  reason?: string;
};

export type WorkbenchCompanyClues = {
  as_of: string;
  industry?: string | null;
  business: WorkbenchCompanyBusiness;
  earnings: {
    status: string;
    source?: string;
    reason?: string;
    report_period?: string;
    ann_date?: string | null;
    available_rule?: string;
    data?: { revenue_yoy?: number | null; profit_yoy?: number | null; ocf_ps?: number | null };
  };
  customer_orders: {
    status: string;
    reason: string;
    items: Array<{ title: string; summary?: string; snippet?: string; channel?: string; date: string; source: string; url?: string }>;
  };
  recurrence: {
    since: string;
    until: string;
    hot_dates: string[];
    limit_up_dates: string[];
    hot_snapshot_days: number;
    limit_up_snapshot_days: number;
  };
};

export type WorkbenchHotBoardRow = {
  code: string;
  name: string;
  rank?: number | null;
  up_rank?: number | null;
  rank_jump?: number | null;
  price?: number | null;
  change_pct?: number | null;
  both?: boolean;
  board?: 'rank' | 'up' | string | null;
  keywords?: Array<{ concept: string; heat: number }>;
  /** 东财 F10 核心题材（过滤后的题材词，不含行业/地域/昨日涨停等状态） */
  concept_boards?: string[];
  /** 图形形态：当前只有「底部回踩再涨」；用户 2026-12-13 口径 */
  pattern?: {
    key: string;
    label: string;
    base_low?: number | null;
    swing_high?: number | null;
    pullback_low?: number | null;
    base_gain_pct?: number | null;
    pullback_pct?: number | null;
    pullback_days?: number | null;
    close?: number | null;
    ma20?: number | null;
    concept_count?: number | null;
    score?: number | null;
    resume?: boolean;
  } | null;
  /** 逐只「为什么热」：涨停/涨幅 + 概念标签 + 消息 + 近 5 日涨幅（AI 或证据原文） */
  why?: string | null;
  why_src?: 'ai' | 'evidence' | null;
  /** 做什么 + 内外销结构：境外占比直接取半年报/年报「按地区分类」的境外收入占比 */
  business?: WorkbenchCompanyBusiness;
  company_clues?: WorkbenchCompanyClues;
  evidence?: {
    limit_up?: string;
    broken?: string;
    /** 连板数（首板=1） */
    boards?: number | null;
    /** 涨停统计，东财口径如 "8/4" = 8 天 4 板 */
    limit_stat?: string;
    industry?: string;
    /** 换手率 % */
    turnover?: number | null;
    amount_yi?: number | null;
    float_mv_yi?: number | null;
    /** 封板主动性 0-100（封板时间 / 量比 / 成交占流通市值 / 首板加权） */
    initiative?: number | null;
    surge?: number;
    ret5?: number | null;
    ret20?: number | null;
    lhb_net_wan?: number;
    lhb_reason?: string;
    news?: string[];
    concepts?: string[];
  } | null;
};

/** 「近 N 日炸过板、今天涨停」的交叉名单：只描述事实，不给买卖结论。 */
export type WorkbenchRecentBreaks = {
  status: string;
  reason?: string;
  as_of?: string;
  window_days?: number;
  limit_up_total?: number;
  matched?: number;
  ratio_pct?: number | null;
  limitation?: string;
  rows?: Array<{
    code: string;
    name: string;
    break_date: string;
    break_count: number;
    break_close?: number | null;
    seal_close?: number | null;
    first_seal?: string;
    amount_yi?: number | null;
    ret_from_break_pct?: number | null;
    days_since_break?: number | null;
  }>;
};

export type WorkbenchHotBoard = {  status: string;
  reason?: string;
  stale?: boolean;
  as_of?: string;
  /** 热度快照对应的行情交易日（周末/节假日回落到上一交易日） */
  quote_date?: string;
  /** 当天自然日 */
  today?: string;
  /** 今天是不是交易日 */
  today_is_trading?: boolean;
  /** 休市时的说明：「2026-11-28 非交易日：热榜是当天数据，涨幅按 11-27」 */
  calendar_note?: string;
  /** 当天这轮抓取失败、退回上一份快照时的说明（抓取失败 ≠ 今天没热点） */
  grab_failed_note?: string;
  grab_failed?: boolean;
  generated_at?: string;
  source?: string;
  rows?: WorkbenchHotBoardRow[];
  up_rows?: WorkbenchHotBoardRow[];
  hot_concepts?: Array<{ concept: string; count: number }>;
  /** 按两榜实际有解释的行数计，不按模型是否有返回计。 */
  reason_status?: 'ok' | 'partial' | 'missing';
  reason_total?: number;
  reason_matched?: number;
  reason_fallback?: number;
  /** 板块级催化：为什么这条线在热（政策 / 外部限制 / 产业景气） */
  macro_note?: string | null;
  macro_status?: 'ok' | 'missing' | string;
  /** ai = LLM 归纳；evidence = LLM 没生成，直接罗列标题事实 */
  macro_src?: 'ai' | 'evidence' | 'missing' | string;
  macro_evidence?: Array<{
    date: string;
    title: string;
    /** 政策 / 外部 / 产业 / 其它 */
    kind?: string;
    sectors?: string[];
    strength?: number | null;
  }>;
  macro_evidence_total?: number;
  coverage?: { rank_rows?: number; up_rows?: number; picked?: number; up_picked?: number; both?: number };
  /** AI 归纳：主线 / 值得盯 / 风险 */
  ai_summary?: string | null;
  summary_status?: string;
  failures?: string[];
  /** 降级提示：榜单拿到了，但报价接口失败、名称/涨跌幅改用本地数据 */
  warnings?: string[];
  limitations?: string[];
};

export type WorkbenchReviewItem = {
  company_clues?: WorkbenchCompanyClues;
  code: string;
  name: string;
  change_pct?: number | null;
  price?: number | null;
  limit_price?: number | null;
  amount?: number | null;
  turnover?: number | null;
  float_mv?: number | null;
  seal_amount?: number | null;
  boards?: number | null;
  break_count?: number | null;
  first_seal?: string | null;
  limit_stat?: string | null;
  amplitude?: number | null;
  industry?: string | null;
  initiative?: WorkbenchLimitUpInitiative;
  /** 炸板池专用：首封后跌破涨停价的时间与炸板瞬间成交额（本地窗口缓存，未算时为空） */
  break_window?: {
    status?: string | null;
    method?: string | null;
    break_time?: string | null;
    moment_amount?: number | null;
    moment_ratio?: number | null;
    open_amount?: number | null;
    open_ratio?: number | null;
    /** 封板成交额：首次封板后在涨停价成交的累计金额；封板大单买只统计主动买盘中 ≥20 万的快照 */
    seal_trade_amount?: number | null;
    seal_trade_ratio?: number | null;
    seal_buy_amount?: number | null;
    seal_sell_amount?: number | null;
    seal_big_buy_amount?: number | null;
    seal_big_sell_amount?: number | null;
    super_net?: number | null;
    big_net?: number | null;
    seal_time?: string | null;
  };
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
  /** initiative：按主动性排序；缺字段时按旧口径（连板数） */
  limit_up_sort?: string;
  initiative_rule?: string;
  float_mv_source?: string;
  limit_up: WorkbenchReviewItem[];
  broken: WorkbenchReviewItem[];
  industry_limit_up: Array<{ industry: string; count: number; share: number }>;
  industry_broken: Array<{ industry: string; count: number; share: number }>;
  /** 完整行业计数：{ 行业: { limit_up, broken } }（含只有炸板的行业）；旧快照可能没有 */
  sector_counts?: Record<string, { limit_up: number; broken: number }>;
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

export type WorkbenchTrackProgress = {
  window_days: number;
  /** 炸板日到 as_of 的交易日数（as_of 当天记 0） */
  elapsed_days: number;
  days_left: number;
  max_day_ret?: number | null;
  max_cum_ret?: number | null;
  triggered: boolean;
  expired: boolean;
  /** pending / watching / triggered / expired */
  status: string;
  reason: string;
};

export type WorkbenchFollowupSeriesPoint = {
  date: string;
  close?: number | null;
  day_ret?: number | null;
  cum_ret?: number | null;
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
  /** 炸板后是否又收盘涨停（能不能低吸的第一层事实） */
  reseal?: {
    sealed_again: boolean;
    first_date?: string | null;
    days_after?: number | null;
    times?: number;
    within_window?: boolean;
  };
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
    /** 炸板日之后每个交易日的单日/累计涨跌（多日走势） */
    series?: WorkbenchFollowupSeriesPoint[];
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
    max_day_ret?: number | null;
    recovered?: boolean;
    held?: boolean;
    /** 是否还值得继续观察（窗口内没有像样反弹就到期） */
    track?: WorkbenchTrackProgress;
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
  /** 该组里已经「不再观察」的只数 */
  expired_count?: number;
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
    watching?: number;
    triggered?: number;
    expired?: number;
    /** 有后续交易日但缺收盘数据（停牌/数据源缺失），不判断到期 */
    no_data?: number;
    track_status?: Record<string, number>;
    labels?: Record<string, number>;
    grades?: Record<string, number>;
    repeat_touch?: number;
    first_touch?: number;
    /** 炸板后又收盘涨停的事件数（不区分窗口） */
    resealed?: number;
    /** 其中落在观察窗口内的 */
    resealed_within_window?: number;
    /** 观察窗口（交易日），与 resealed_within_window 同口径 */
    observe_window_days?: number;
  };
  watchlist?: WorkbenchTouchWatch[];
  hot_industries?: { industry: string; count: number }[];
  groups: WorkbenchFollowupGroup[];
  limitations: string[];
};

/** 首页只读摘要：炸板跟踪本体在 /workbench/broken-followup 独立页面 */
export type WorkbenchBrokenFollowupBrief = {
  status: string;
  reason?: string;
  as_of?: string | null;
  days?: number;
  per_day?: number;
  /** 观察窗口（交易日）：满窗口没有像样反弹就「不再观察」 */
  window_days?: number;
  generated_at?: string | null;
  summary: {
    events?: number | null;
    watching?: number | null;
    triggered?: number | null;
    expired?: number | null;
    pending?: number | null;
    supported?: number | null;
    dumped?: number | null;
  };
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

export type WorkbenchStockNewsItem = {
  title: string;
  summary?: string;
  url?: string | null;
  source?: string | null;
  source_label?: string | null;
  published_at?: string | null;
  codes?: string[];
  names?: string[];
  /** 利好 / 利空 / 多空混杂 / 中性（只看标题，不做买卖结论） */
  polarity?: string;
  /** 个股事件（业绩/订单/股东/监管）或 热度票（热榜/涨停）；边角新闻不会出现在 items 里 */
  tier?: '个股事件' | '热度票' | '行业盘面' | '泛提及';
  /** 命中词：事件词或盘面词，用来说明为什么这条被判为有价值/边角 */
  tier_reason?: string;
  /** 标题里的票是否在今日热榜/涨停名单里 */
  hot?: boolean;
};

export type WorkbenchStockRisk = {
  code: string;
  name?: string;
  level: string;
  label: string;
  title: string;
  date?: string;
};

export type WorkbenchStockEvent = {
  event_id: string;
  code: string;
  name: string;
  date: string;
  published_at?: string;
  title: string;
  summary?: string;
  source?: string;
  url?: string;
  event_type: 'risk_critical' | 'risk' | 'order_big' | 'order' | 'order_cancel' | string;
  event_label: string;
  polarity: string;
  risk_level?: 'critical' | 'medium' | string | null;
  catalyst_stage?: string | null;
  order_amount_yi?: number | null;
  confidence?: string;
  analysis?: string;
  ai_analysis?: string | null;
  ai_generated_at?: string | null;
  /** 同一股票同类别重复报道合并后的条数（保留最新一条） */
  merged_count?: number;
  /** 被合并条目覆盖的自然日（升序），如 12-22~12-23 的跨日复述 */
  merged_dates?: string[];
  /** 同股同日被并入本事件的市场快讯条数（市场快讯列表不再重复展示） */
  merged_market_count?: number;
  market_refs?: Array<{
    title?: string | null;
    summary?: string | null;
    source_label?: string | null;
    published_at?: string | null;
    url?: string | null;
    polarity?: string | null;
    tier?: string | null;
  }>;
};

export type WorkbenchStockNews = {
  status: string;
  reason?: string | null;
  review_date?: string | null;
  /** 实际读到的快讯快照日期（可能是上一个自然日） */
  news_as_of?: string | null;
  watched?: number;
  market_total?: number;
  matched?: number;
  /** 命中个股事件词的条数 */
  event_matched?: number;
  /** 命中热榜/涨停的条数 */
  hot_matched?: number;
  /** 被判为边角（行业盘面/泛提及）而隐藏的条数 */
  hidden_count?: number;
  hidden?: WorkbenchStockNewsItem[];
  /** 与同股同日采集事件重复、已并入事件条目的市场快讯数 */
  merged_into_events?: number;
  merged_note?: string | null;
  items: WorkbenchStockNewsItem[];
  /** 采集股票里的事件（立案/被抓/订单/大单），独立于市场快讯 items */
  collected_events?: WorkbenchStockEvent[];
  collected_as_of?: string | null;
  collected_counts?: Record<string, number>;
  collected_scanned?: number;
  collected_status?: string;
  collected_reason?: string;
  collected_limitations?: string[];
  /** critical 风险代码表：其它策略行命中时标红 */
  risk_codes?: Record<string, WorkbenchStockRisk>;
  event_ai?: {
    status: string;
    prompt_version?: string;
    generated_at?: string | null;
    model?: string | null;
    covered?: number;
    eligible?: number;
    reason?: string;
  };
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
  source?: string;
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
  /** true = 当日没有账本，显示的是不晚于复盘日的最新一份 */
  stale?: boolean;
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
  /** 筛选类（趋势质量/双低/缩量回踩）：价值与质量口径，不是短线口径，默认折叠 */
  other?: WorkbenchLedgerRow[];
  other_note?: string;
  /** 旧字段：龙虎榜回溯已于 2026-12-18 下线，接口固定返回空数组 */
  replay?: WorkbenchLedgerRow[];
  generated_from?: string;
};

export const REVIEW_DELAY_DAYS = 7;

export type TrackReviewTarget = {
  track_id: string;
  hypothesis_key: string;
  status: string;
  revision: number;
};

export type TrackReviewDecision = 'continue' | 'extend' | 'close';

export type TrackReviewResult = {
  ok: boolean;
  track_id: string;
  action_id: string;
  revision: number;
  status: string;
  next_review_at: string | null;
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
  /** 与 changed 同口径，从全量中筛选后再裁剪，不是在 rows 上重算。 */
  changed_rows?: WorkbenchResearchObserveRow[];
  waiting?: Array<{
    track_id: string;
    review_tracks?: TrackReviewTarget[];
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

/** 策略矩阵精选：每晚 matrix_daily 算出的「今天哪些票命中策略」 */
export type WorkbenchStrategyPicks = {
  status: string;
  reason?: string;
  /** 矩阵产物日期；可能与复盘日不同（当天没跑就用最近一份） */
  as_of?: string | null;
  stale?: boolean;
  total: number;
  market_regime?: string | null;
  /** lane 分组计数：图形优先 / 吸筹观察 / 趋势补充 */
  lane_summary?: Record<string, number>;
  /** 各策略命中数，含 0（业绩空窗期时业绩为 0，说明「没公告」不是「没跑」） */
  by_strategy?: Array<{ id: string; label: string; count: number }>;
  /** 质检档与高频风险：按命中的全部票统计，不只前 N 只 */
  quality_summary?: {
    bands?: Record<string, number>;
    top_flags?: Array<{ flag: string; count: number }>;
  };
  rows?: Array<{
    code: string;
    name?: string | null;
    priority_score?: number | null;
    quality_label?: string | null;
    lane?: string | null;
    strategies?: string[];
    summary?: string;
    risks?: string[];
  }>;
  note?: string;
};

/** 事件方向：对哪些板块/环节偏利好或偏利空，证据不足时明确写不明确。 */
export type WorkbenchMarketEventDirection = {
  verdict: string;
  summary: string;
  positive: string[];
  negative: string[];
  reason: string;
  limits: string;
  horizon: string;
  confidence: string;
};

/** 同复盘日的重要事件；原文事实、产业结构与模型线索分开，不代表定价结论。 */
export type WorkbenchMarketEvent = {
  id: string;
  title: string;
  category: string;
  /** 原文事实状态：confirmed / proposed / denied / announced / reported / unverified */
  fact_status?: string;
  fact_status_label?: string;
  /** 上市关系单独判断：denied / no_comment / unverified */
  listing_status?: string;
  listing_status_label?: string;
  group_evidence?: string;
  listing_evidence?: string;
  first_published_at: string;
  last_published_at?: string;
  /** P1 留存：本机首次生成该事件卡的时间（不是新闻发布时间） */
  first_seen_at?: string;
  /** 全部来源都在收盘后；混合来源时为 false，详情看 has_after_close */
  after_close: boolean;
  has_pre_market?: boolean;
  has_lunch_break?: boolean;
  has_intraday?: boolean;
  has_after_close?: boolean;
  fact: string;
  sources: Array<{ title: string; published_at: string; source_label: string; after_close?: boolean; session?: string; url: string | null }>;
  /** 方向：对哪些板块偏利好/偏利空；旧缓存可能没有这个字段 */
  direction?: WorkbenchMarketEventDirection;
  event_type?: string;
  major_tier?: number;
  /** 题材热点的聚合名（如 DeepSeek）；普通重大事件没有 */
  theme?: string;
  impact: string;
  checkpoints: string[];
  risk: string;
  observation: string;
  stock_clues: Array<{
    code: string; name: string; reason: string; in_watchlist: boolean;
    source_title: string; source_url: string | null;
  }>;
  market: {
    status: string;
    note: string;
    stocks: Array<{
      code: string; name: string; kind: 'limit_up' | 'broken';
      change_pct?: number | null; first_seal?: string | null;
    }>;
    sectors: Array<{
      industry: string; board_change?: number | null; limit_up?: number | null; broken?: number | null;
    }>;
  };
};

export type WorkbenchMarketEvents = {
  as_of: string;
  status: 'ok' | 'limited' | 'pending';
  reason?: string | null;
  total: number;
  items: WorkbenchMarketEvent[];
  /** 个股快讯聚合出的题材热点：消息/传闻，只作炒作线索，不是已确认重大事件 */
  hot_themes?: WorkbenchMarketEvent[];
  hot_theme_note?: string | null;
  coverage: Array<{ label: string; status: string; count: number; reason?: string }>;
  limitations: string[];
};

export type WorkbenchDefensiveMoatRow = {
  code: string;
  name: string;
  industry?: string;
  close?: number | null;
  is_main: boolean;
  status: string;
  streak: number;
  grace_days: number;
  grade: string;
  grade_label: string;
  grade_tone: string;
  labels: string[];
  dimensions: string[];
  dimension_count: number;
  /** 至少 4 个标签：跨维度证据更完整，不是简单按标签数量机械加分 */
  multi_dimension: boolean;
  trend_label?: boolean;
  business: {
    qualified: boolean;
    hard_ok?: boolean;
    growth_ok?: boolean;
    growth_reasons?: string[];
    reasons: string[];
  };
  defense: {
    qualified: boolean;
    checks: Record<string, boolean>;
    reasons: string[];
  };
  financial: {
    report_period?: string | null;
    report_ann_date?: string | null;
    report_lag_periods?: number | null;
    net_profit_yi?: number | null;
    revenue_yoy_pct?: number | null;
    net_profit_yoy_pct?: number | null;
    roe_pct?: number | null;
    roe_caliber?: string | null;
    dividend_yield_pct?: number | null;
    dividend_annual_yield_pct?: number | null;
    dividend_ttm_yield_pct?: number | null;
    dividend_period?: string | null;
    dividend_status?: string;
    dividend_note?: string;
    yield_outlier?: boolean;
  };
  price: {
    /** 当天收盘涨跌幅（最新交易日收盘 ÷ 前收 - 1，%） */
    day_chg_pct?: number | null;
    ret20_pct?: number | null;
    excess20_pp?: number | null;
    ret5_pct?: number | null;
    vol60_pct?: number | null;
    max_dd60_pct?: number | null;
    down_days?: number;
    win_days?: number;
    win_rate_pct?: number | null;
    avg_down_day_ret_pct?: number | null;
    avg_excess_down_pp?: number | null;
    big_down_days?: number;
    big_down_win_rate_pct?: number | null;
    worst_index_days?: Array<{ date: string; index_ret_pct: number; stock_ret_pct: number; excess_pp: number }>;
    amount20_yi?: number | null;
    up_days20?: number;
    max_up_streak20?: number;
    max_yang_streak20?: number;
    ma20?: number | null;
    dist_ma20_pct?: number | null;
    structure_ok?: boolean;
  };
  structure?: {
    ok?: boolean;
    up_ratio_pct?: number;
    max_down_streak?: number;
    down_streak_ge3?: number;
    cur_down_streak?: number;
    net10_pct?: number;
    up10_days?: number;
    reason?: string;
  };
  fixed_watch: boolean;
  fixed_groups: string[];
  fixed_notes?: string[];
  reason?: string;
  ai_text?: string | null;
  ai_generated_at?: string | null;
  spark_bars?: Array<[number, number, number, number]>;
  /** 最近 5 份历史快照里的入选情况；首次运行没有历史 */
  history?: Array<{ as_of?: string; is_main: boolean; status?: string }>;
};

export type WorkbenchDefensiveMoat = {
  status: string;
  reason?: string;
  as_of: string;
  computed_at?: string;
  stale?: boolean;
  history_view?: boolean;
  first_run: boolean;
  prev_as_of?: string | null;
  market: {
    label?: string;
    hs300_ret20_pct?: number | null;
    hs300_above_ma20?: boolean;
    hs300_close?: number;
    note?: string;
  };
  params?: Record<string, unknown>;
  funnel: Array<{ key: string; label: string; remaining: number }>;
  counts: {
    candidates?: number;
    new_today?: number;
    multi_dimension?: number;
    grade_c?: number;
    weakening?: number;
    fixed_watch?: number;
    fixed_watch_rows?: number;
    fixed_watch_hidden?: number;
    pending?: number;
    base?: number;
  };
  rows: WorkbenchDefensiveMoatRow[];
  watch_rows: WorkbenchDefensiveMoatRow[];
  pending_rows: WorkbenchDefensiveMoatRow[];
  limitations?: string[];
  note?: string;
  ai?: {
    status: string;
    prompt_version?: string;
    generated_at?: string | null;
    model?: string | null;
    covered?: number;
    eligible?: number;
    eligible_codes?: string[];
    reason?: string;
    generated_now?: number;
  };
};

export type WorkbenchSlowClimbRow = {
  code: string;
  name: string;
  industry?: string;
  close?: number | null;
  sources?: string[];
  is_slow_climb?: boolean;
  is_moat?: boolean;
  moat_main?: boolean;
  moat_status?: string | null;
  moat_streak?: number | null;
  grade: string;
  grade_label: string;
  grade_tone?: string;
  business?: WorkbenchDefensiveMoatRow['business'];
  financial?: WorkbenchDefensiveMoatRow['financial'];
  price?: WorkbenchDefensiveMoatRow['price'];
  structure?: WorkbenchDefensiveMoatRow['structure'];
  labels?: string[];
  fixed_watch?: boolean;
  fixed_groups?: string[];
  ai_text?: string | null;
  reason?: string;
  spark_bars?: Array<[number, number, number, number]>;
  slow?: {
    chg20_pct?: number | null;
    up_day_ratio?: number | null;
    median_abs_ret?: number | null;
    max_pullback_pct?: number | null;
    recovery_days?: number | null;
    ma10?: number | null;
    ma20?: number | null;
    from_high_pct?: number | null;
    phase?: string | null;
    stage?: string | null;
    slow_grade?: string | null;
    nmc_yi?: number | null;
    vol_ratio20_60?: number | null;
    lhb_days?: number | null;
    lhb_net_wan?: number | null;
    lhb_seat?: string | null;
    lhb_seat_short?: string | null;
    lhb_seat_days?: number | null;
    lhb_seat_net_wan?: number | null;
    market_ret20_pct?: number | null;
    market_weak?: boolean | null;
    why?: string | null;
    move?: WorkbenchTriggerItem['move'];
    spark?: number[];
    spark_bars?: Array<[number, number, number, number]>;
  } | null;
};

export type WorkbenchSlowClimb = {
  status: string;
  reason?: string;
  as_of?: string;
  stale?: boolean;
  market?: {
    label?: string;
    hs300_ret20_pct?: number | null;
    note?: string;
  };
  counts?: {
    total?: number;
    slow_climb?: number;
    moat?: number;
    both?: number;
    qualified?: number;
    grade_a?: number;
    grade_b?: number;
    grade_c?: number;
    grade_d?: number;
  };
  rows: WorkbenchSlowClimbRow[];
  limitations?: string[];
};

export type WorkbenchLongtermPoolRow = {
  code: string;
  name?: string | null;
  industry?: string | null;
  score?: number;
  rank?: number;
  status?: string;
  first_selected?: string;
  last_selected?: string;
  months_in_pool?: number;
  days_in_pool?: number;
  tags?: string[];
  thesis?: string;
  score_parts?: Record<string, number>;
  metrics?: {
    close?: number | null;
    ma120?: number | null;
    avg_amount_20d?: number | null;
    positive_month_ratio?: number | null;
    return_12m_pct?: number | null;
    max_drawdown_250d_pct?: number | null;
    slow_climb?: boolean;
    report_period?: string;
    net_profit?: number | null;
    net_profit_yoy?: number | null;
    revenue_yoy?: number | null;
    roe?: number | null;
    net_profit_yoy_prev1?: number | null;
    net_profit_yoy_prev2?: number | null;
    holder_period?: string;
    holder_change_pct?: number | null;
    holders?: number | null;
    prev_holders?: number | null;
    institution_period?: string;
    institution_change_pct?: number | null;
    institution_holder_count?: number | null;
  };
  live?: { date?: string; close?: number | null; day_pct?: number | null };
  /** 近 30 个交易日复权 OHLC（列表迷你日 K） */
  spark_bars?: Array<[number, number, number, number]>;
};

export type WorkbenchLongtermPool = {
  status: string;
  reason?: string;
  as_of?: string | null;
  snapshot_as_of?: string | null;
  rule_version?: string;
  rebalance?: string;
  next_review_month?: string;
  pool_size?: number;
  qualified_count?: number;
  pool_count?: number;
  needs_review?: boolean;
  rule_texts?: string[];
  rows?: WorkbenchLongtermPoolRow[];
  exits?: Array<{ code: string; name?: string | null; industry?: string; reason?: string; exit_date?: string; first_selected?: string }>;
  alternatives?: Array<{ code: string; name?: string | null; industry?: string; score?: number; tags?: string[] }>;
  limitations?: string[];
};

export type WorkbenchHundredDayHighRow = {
  code: string;
  name?: string | null;
  industry?: string | null;
  theme?: string | null;
  close?: number | null;
  day_pct?: number | null;
  latest_high?: number | null;
  window_high?: number | null;
  new_high_window?: number | null;
  market_cap_yi?: number | null;
  breakout_quality_score?: number | null;
  chart_pattern_label?: string | null;
  chart_pattern_summary?: string | null;
  breakout_volume_ratio?: number | null;
  distance_to_new_high_pct?: number | null;
  minervini_template_passed?: boolean | null;
  previous_hit_count?: number | null;
  latest_previous_hit_date?: string | null;
  recent_hit_dates?: string[];
  reason?: string;
  cause_tags?: string[];
  updated_at?: string | null;
};

export type WorkbenchHundredDayHigh = {
  status: string;
  reason?: string;
  as_of?: string;
  signal_type?: string;
  window?: number;
  count?: number;
  rows: WorkbenchHundredDayHighRow[];
  limitation?: string;
};

export type WorkbenchHome = {
  as_of: string;
  /** 复盘（涨停/炸板）所用交易日；日线未同步完时与 as_of 不同 */
  review_as_of?: string;
  data_coverage?: { date?: string | null; bars?: number; peak?: number; ratio?: number };
  /** 后端缓存标记：true 表示直接返回了缓存结果（进程内 5 分钟 / 磁盘 30 分钟） */
  cached?: boolean;
  /** 磁盘缓存已过期：先返回上一轮结果，后端正在后台重算（stale-while-revalidate） */
  stale?: boolean;
  /** 是否已排上后台重算（同 key 每分钟最多一次） */
  rebuilding?: boolean;
  /** 复盘还没生成好：后端只排队不算，页面每 3 秒自动重试 */
  pending?: boolean;
  stale_reason?: string;
  generated_at?: string;
  cache_ttl_seconds?: number;
  market: WorkbenchMarket;
  sections: {
    market_review: WorkbenchMarketReview;
    important_events?: WorkbenchMarketEvents;
    /** 今日热榜：东财人气榜 + 飙升榜 + 热度关键词 + AI 归纳（只读快照） */
    hot_board?: WorkbenchHotBoard;
    /** 策略矩阵精选：业绩强势 / 百日新高 / 趋势龙头（只读矩阵产物，明细在个人策略页） */
    strategy_picks?: WorkbenchStrategyPicks;
    /** 弱市防守 · 逆势慢牛：业绩资格 + 防守指标 + 画像标签 + 历史状态 */
    defensive_moat?: WorkbenchDefensiveMoat;
    /** 小涨连绵 × 弱市防守合并列表：统一业绩分级，可按业绩/涨幅/回撤/抗跌率排序 */
    slow_climb?: WorkbenchSlowClimb;
    /** ⑧ 强势票：近 5 日涨得最好的票（本地行情库计算，价格事实） */
    strong_watch?: WorkbenchStrongWatch;
    /** 持续强板块：行业/概念 3/5/10/20 日窗口，多日持续性不按单日重排 */
    sector_persistence?: WorkbenchSectorPersistence;
    /** 今日聚焦池：注意力 × 资金 × 结构三线交集，只出 10~15 只 */
    focus_pool?: WorkbenchFocusPool;
    review_shortlist?: WorkbenchShortlist;
    stock_catalysts?: StockCatalystReview;
    /** 炸板跟踪摘要（只读缓存，不触发计算；明细在独立页面） */
    broken_followup_brief?: WorkbenchBrokenFollowupBrief;
    news?: WorkbenchNews;
    /** 只保留「和我在看的票相关」的快讯（标题含名称/代码），带利好/利空标签 */
    stock_news?: WorkbenchStockNews;
    source_health?: WorkbenchSourceHealth;
    lhb?: WorkbenchLhb;
    review_ledger?: WorkbenchReviewLedger;
    /** 近 N 日炸过板、今天涨停的交叉名单（炸板跟踪能不能低吸的第一层事实） */
    recent_breaks?: WorkbenchRecentBreaks;
    research_observe?: WorkbenchResearchObserve;
    /** 当日百日新高（kline_signal_snapshot，不是历史验证账本） */
    hundred_day_high?: WorkbenchHundredDayHigh;
    /** ⑦ 长线观察：月度长线池（业绩+筹码+慢牛；老成员未破硬门槛不换股） */
    longterm_pool?: WorkbenchLongtermPool;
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
    longterm_changes?: {
      status: string;
      reason?: string;
      count?: number;
      visible_count?: number;
      hidden_no_launch?: number;
      hidden_rows?: Array<{ code?: string; name?: string | null; reason?: string }>;
      tracking_count?: number;
      limitation?: string;
      /** 机构/户数等低频证据是否直接读了磁盘缓存（夜间预热） */
      from_cache?: boolean;
      /** 缓存计算时间（ISO） */
      computed_at?: string;
      hypothesis_options?: WorkbenchLongtermHypothesis[];
      default_review_days?: number;
      rows: Array<{
        code: string;
        name?: string | null;
        industry?: string | null;
        hypothesis_key: string;
        hypothesis: string;
        review_tracks?: TrackReviewTarget[];
        evidence_status?: string;
        tracked?: boolean;
        status?: string;
        branch?: string;
        /** 长线启动痕迹：launch / extended / none / unknown；none 不展示 */
        launch?: {
          state: string;
          has_launch?: boolean;
          data_status?: string;
          reason?: string;
          ret5_pct?: number | null;
          ret10_pct?: number | null;
          up_days10?: number;
          max_gain10_pct?: number;
          amt5_20?: number | null;
          long_flat?: boolean;
        };
        last_checked_at?: string | null;
        next_review_at?: string | null;
        disclosure?: WorkbenchLongtermDisclosure;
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
      review_tracks?: TrackReviewTarget[];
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
  /** 快照保留的实际行情区间。百分数已经乘过 100；旧快照没有此字段。 */
  move?: {
    start_date: string | null;
    end_date: string | null;
    trading_days: number;
    change_pct: number;
    pct_per_day: number;
  };
  code: string;
  name?: string;
  board: string;
  close?: number | null;
  trigger?: string;
  severity?: string;
  drawdown_pct?: number;
  days_since_peak?: number;
  /** quick_pullback：底部→波段高→回踩低点→今天再涨 */
  base_low?: number;
  base_date?: string | null;
  swing_high?: number;
  swing_date?: string | null;
  swing_age_days?: number;
  rally_days?: number;
  rally_gain_pct?: number;
  pullback_low?: number;
  pullback_date?: string | null;
  pullback_days?: number;
  pullback_pct?: number;
  resume_delay_days?: number;
  resume_pct?: number;
  volume_shrink?: number | null;
  /** crash_stall：起涨幅度 / 峰后跌幅 / 下跌天数 / 止跌日涨跌 / 规模与换手 */
  run_up_pct?: number;
  drop_pct?: number;
  drop_days?: number;
  peak_age_days?: number;
  /** sharp_drop：高点日期 / 高点收盘（今日涨跌复用下方 today_pct） */
  peak_date?: string | null;
  peak_close?: number;
  /** sharp_drop：下跌过程中的失败反弹（低点反弹 ≥6%、次一交易日收跌） */
  rebound_flags?: string[];
  rebound_note?: string | null;
  failed_rebound_pct?: number | null;
  failed_rebound_date?: string | null;
  failed_rebound_next_day_pct?: number | null;
  /** sharp_drop：连续小阳线（修复过程） */
  small_yang_days?: number;
  small_yang_pct?: number | null;
  small_yang_start_date?: string | null;
  /** crash_stall：起涨段最大连板 / 5 日最大涨幅（limit_up_days 见下方通用字段） */
  max_limit_up_streak?: number;
  max_5d_gain_pct?: number;
  /** stall：行业（用于剔除建筑/煤炭等低弹性行业） */
  industry?: string;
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
  /** 后端拼好的「为什么被列出来」（触发条件 + 关键数字），页面直接展示 */
  why?: string;
  /** 走强专用：近 20 日涨幅 / 距 20 日高点 / 近 30 天有业绩事件 */
  gap_high20_pct?: number | null;
  earnings_event?: boolean;
  /** wave_up（涨停波段）：20 日内涨停次数 / 近 5 日涨停次数 / 20 日涨幅 / 量能放大 / 距 20 日高 / 最深回调 */
  limit_up_days?: number;
  recent_limit_up?: number;
  volume_expand?: number;
  close_to_high_pct?: number;
  worst_pullback_pct?: number | null;
  /** 与模板图形（九阳/冰山）的单日收益相关系数，仅描述「像不像」 */
  shape_sim?: number | null;
  /** early / mid / extended：只描述已经走了多远 */
  stage?: string;
  /** 近 30 个交易日收盘价（迷你 K 线用，只做视觉参考） */
  spark?: number[];
  /** sharp_drop：近 30 个交易日 OHLC，[open, high, low, close]，不带日期 */
  spark_bars?: Array<[number, number, number, number]>;
  /** slow_climb（小涨连绵）：涨跌天数占比 / 波动 / 回撤 / 收回 / 均线 / 阶段 / 龙虎榜 / 大盘环境 */
  up_day_ratio?: number;
  median_abs_ret?: number;
  max_pullback_pct?: number;
  recovery_days?: number;
  ma10?: number | null;
  ma20?: number | null;
  from_high_pct?: number;
  /** climbing（贴新高）/ pullback（回踩中） */
  phase?: string;
  /** A（回撤 ≤15%）/ B（15%~22% 但快速收回） */
  grade?: string;
  vol_ratio20_60?: number | null;
  market_ret20_pct?: number | null;
  market_weak?: boolean;
  /** 小涨连绵的资金接力：港资净买 / 反复出现的游资席位 / 该席位出现天数与净买 / 东财（量化散户）天数 */
  lhb_north_wan?: number;
  lhb_seat?: string | null;
  lhb_seat_short?: string | null;
  lhb_seat_days?: number;
  lhb_seat_net_wan?: number;
  lhb_retail_days?: number;
  /** stall：20 日均换手低于阈值 → 筹码稳定，只展示不加过滤 */
  chips_stable?: boolean;
  /** stall（2026-11-30）：今天动没动 —— 收阳 / 明显异动（≥3% 或阳线放量）/ 涨停 / 今日涨跌 / 成交额放大倍数 */
  today_yang?: boolean;
  today_strong?: boolean;
  today_limit_up?: boolean;
  today_pct?: number | null;
  amount_ratio?: number | null;
  /** stall / crash_stall 在榜历史：连续在榜天数 / 近 N 日出现次数 / 快照覆盖天数 */
  streak_days?: number;
  on_list_days?: number;
  appear_times?: number;
  history_days?: number;
  /** crash_stall（2026-11-30）：首次进榜日 / 进榜第几天 / 相对信号日 / 最大反弹 / 反弹状态 */
  first_seen?: string;
  age_days?: number;
  signal_close?: number;
  ret_since_signal_pct?: number;
  max_bounce_pct?: number;
  /** 二波启动 / 未反弹 / 反弹中 / 已反弹 / 失效 */
  bounce_state?: string;
};

export type WorkbenchTrack = {
  track_id: string;
  hypothesis_key: string;
  title: string;
  status: string;
  horizon: string;
  business_layer: string;
  revision: number;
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

/** 长线假设分类（config/longterm_hypotheses.json）：建案下拉用，不在页面里写死。 */
export type WorkbenchLongtermHypothesis = {
  key: string;
  label: string;
  hint?: string;
};

export type WorkbenchLongtermHypotheses = {
  status: string;
  items: WorkbenchLongtermHypothesis[];
  default_review_days: number;
  reason?: string;
};

/** 披露指纹：新披露 / 本地记录未变 / 数据待更新；保留最近人工核验时间。 */
export type WorkbenchLongtermDisclosure = {
  status: string;
  parts?: Record<string, string>;
  description?: string;
  fingerprint_at?: string | null;
  is_change?: boolean;
  has_new_disclosure?: boolean;
  last_checked_at?: string | null;
  reason?: string;
};

export type WorkbenchLongtermTrack = {
  track_id: string;
  code: string;
  name: string;
  title: string;
  hypothesis_key: string;
  horizon: string;
  business_layer: string;
  status: string;
  hypothesis: string;
  invalidation: string;
  next_review_at?: string | null;
};

export type CreateLongtermTrackResult = {
  status: 'created' | 'existing';
  reason?: string;
  track: WorkbenchLongtermTrack;
  default_review_days: number;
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

  /** 持续强板块详情：点击板块后按需取更多代表股、30 日前复权日 K 与业绩/热度标签 */
  async getSectorDetail(
    kind: 'industry' | 'concept',
    name: string,
    asOf?: string,
  ): Promise<WorkbenchSectorDetail> {
    const { data } = await apiClient.get<WorkbenchSectorDetail>(
      '/api/v1/workbench/sector-persistence/detail',
      { params: { kind, name, ...(asOf ? { as_of: asOf } : {}) } },
    );
    return data;
  },

  /** 弱市防守 AI 解释：只覆盖主榜前 8、今日新增、趋势转弱和业绩承压票，结果按同日缓存 */
  async defensiveMoatAi(params?: { date?: string; codes?: string[]; force?: boolean }): Promise<WorkbenchDefensiveMoat> {
    const { data } = await apiClient.post<WorkbenchDefensiveMoat>(
      '/api/v1/workbench/defensive-moat/ai',
      params ?? {},
      { timeout: 300000 },
    );
    return data;
  },

  async reviewTrack(
    track: TrackReviewTarget,
    decision: TrackReviewDecision,
    days?: number,
    note?: string,
  ): Promise<TrackReviewResult> {
    const { data } = await apiClient.post<TrackReviewResult>(
      `/api/v1/workbench/tracks/${encodeURIComponent(track.track_id)}/review`,
      { decision, expected_revision: track.revision, ...(days ? { days } : {}), ...(note ? { note } : {}) },
    );
    return data;
  },

  async undoTrackReview(trackId: string, actionId: string, revision: number): Promise<{ ok: boolean; revision: number }> {
    const { data } = await apiClient.post(`/api/v1/workbench/tracks/${encodeURIComponent(trackId)}/undo`, {
      action_id: actionId,
      expected_revision: revision,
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

  /** 按需重建今日热榜（热榜数据一直在变，盘中想刷新时用） */
  async refreshHotBoard(
    date?: string,
    withAi = true,
  ): Promise<{ ok: boolean; as_of: string; picked: number; up_picked: number; summary_status?: string; failures: string[]; reason?: string }> {
    // 抓取 + 逐只原因 + 宏观归纳串行跑，实测 30~60 秒；用全局 30s 超时会误报失败
    const { data } = await apiClient.post('/api/v1/workbench/hot-board/refresh', null, {
      params: { ...(date ? { date } : {}), with_ai: withAi },
      timeout: 180000,
    });
    return data;
  },

  /** 按需重抓当日快讯（收盘后新闻还在更新） */
  async refreshStockNews(
    date?: string,
  ): Promise<{
    ok: boolean; as_of: string; total?: number; sources?: string[]; failures?: string[]; reason?: string;
    stock_news?: WorkbenchStockNews;
  }> {
    const { data } = await apiClient.post('/api/v1/workbench/stock-news/refresh', null, {
      params: { ...(date ? { date } : {}) },
    });
    return data;
  },

  /** 按需重抓关注对象与今日热榜/涨停的个股新闻并重建采集事件（不做 AI） */
  async refreshStockEvents(
    date?: string,
  ): Promise<{
    ok: boolean; as_of?: string; requested?: number; refreshed?: number; remaining?: number;
    errors?: string[]; reason?: string; stock_news?: WorkbenchStockNews;
  }> {
    const { data } = await apiClient.post('/api/v1/workbench/stock-events/refresh', null, {
      params: { ...(date ? { date } : {}) },
      // 逐只抓取 + 并发约 30~60 秒；给足超时避免前端先断
      timeout: 180000,
    });
    return data;
  },

  /** 对采集股票事件（立案/被抓/订单/大单）做 AI 解释；硬规则始终优先 */
  async stockNewsAi(params?: { date?: string; force?: boolean }): Promise<{
    ok: boolean;
    reason?: string;
    review_date?: string;
    ai?: WorkbenchStockNews['event_ai'];
    stock_news?: WorkbenchStockNews;
  }> {
    const { data } = await apiClient.post('/api/v1/workbench/stock-news/ai', {
      date: params?.date,
      force: params?.force ?? false,
    });
    return data;
  },

  async getReview(date?: string, refresh?: boolean): Promise<WorkbenchMarketReview> {
    const { data } = await apiClient.get<WorkbenchMarketReview>('/api/v1/workbench/review', {
      params: { ...(date ? { date } : {}), ...(refresh ? { refresh: true } : {}) },
    });
    return data;
  },

  async getBrokenFollowup(
    date?: string,
    days?: number,
    perDay?: number,
    refresh?: boolean,
  ): Promise<WorkbenchBrokenFollowup> {
    const { data } = await apiClient.get<WorkbenchBrokenFollowup>('/api/v1/workbench/broken-followup', {
      params: {
        ...(date ? { date } : {}),
        ...(days ? { days } : {}),
        ...(perDay ? { per_day: perDay } : {}),
        ...(refresh ? { refresh: true } : {}),
      },
    });
    return data;
  },

  async getMethods(date?: string): Promise<{ as_of: string; methods: WorkbenchMethodSummary[]; intersections: WorkbenchIntersection[]; limitations: string[] }> {
    const { data } = await apiClient.get('/api/v1/workbench/methods', {
      params: date ? { date } : undefined,
    });
    return data;
  },

  async getLongtermHypotheses(): Promise<WorkbenchLongtermHypotheses> {
    const { data } = await apiClient.get<WorkbenchLongtermHypotheses>('/api/v1/workbench/longterm/hypotheses');
    return data;
  },

  /** 人工建一条长线跟踪（horizon=long）。同代码同假设重复提交返回既有记录。 */
  async createLongtermTrack(payload: {
    code: string;
    hypothesis_key: string;
    hypothesis?: string;
    invalidation?: string;
    review_days?: number;
  }): Promise<CreateLongtermTrackResult> {
    const { data } = await apiClient.post<CreateLongtermTrackResult>('/api/v1/workbench/tracks/longterm', payload);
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
