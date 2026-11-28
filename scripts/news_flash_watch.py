#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""政策/产业快讯实时解读与飞书推送（轮询脚本）。

用法：
    ./.venv-linux/bin/python scripts/news_flash_watch.py --once --dry-run
    ./.venv-linux/bin/python scripts/news_flash_watch.py --once            # 真正推送
    ./.venv-linux/bin/python scripts/news_flash_watch.py --loop            # 常驻轮询
    ./.venv-linux/bin/python scripts/news_flash_watch.py --test-feishu     # 测试飞书绑定

配置见 .env.example 的 NEWS_FLASH_*；飞书收件人优先级：
1. FEISHU_WEBHOOK_URL（自定义机器人 webhook）
2. FEISHU_CHAT_ID（App Bot 主动推送）
3. data/cache/bot/feishu_last_contact.json（机器人最近一次会话；给「栀子花」发条消息即可）
"""

from __future__ import annotations

import argparse
import logging
import sys
import time as time_module
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.news_flash_service import (  # noqa: E402
    FlashConfig,
    append_daily,
    build_prompt,
    fetch_latest_news,
    format_message,
    in_active_window,
    load_daily,
    load_state,
    normalize_title,
    parse_evaluations,
    parse_published,
    push_allowed,
    run_once,
    save_state,
)

logger = logging.getLogger("news_flash")


def _build_evaluator(config: FlashConfig) -> Tuple[Optional[Callable], str]:
    try:
        from src.analyzer import GeminiAnalyzer

        analyzer = GeminiAnalyzer()
    except Exception as exc:  # noqa: BLE001 - LLM 不可用时不阻断轮询
        return None, f"LLM 初始化失败：{type(exc).__name__}: {exc}"[:200]

    def evaluate_chunk(chunk):
        prompt = build_prompt(chunk)
        text = analyzer.generate_text(prompt, max_tokens=config.llm_max_tokens, temperature=0.2)
        evaluations = parse_evaluations(text)
        # 输出被截断/模型返回空时，把这一批二分再试一次；避免整轮一条都评估不出来
        if not evaluations and len(chunk) > 1:
            middle = len(chunk) // 2
            merged = evaluate_chunk(chunk[:middle])
            merged.update(evaluate_chunk(chunk[middle:]))
            return merged
        return evaluations

    def evaluate(items):
        merged = {}
        size = max(1, config.llm_batch_size)
        for start in range(0, len(items), size):
            merged.update(evaluate_chunk(items[start : start + size]))
        return merged

    return evaluate, f"LLM 评估（每批 {config.llm_batch_size} 条）"


def _build_sender() -> Tuple[Optional[Callable[[str], bool]], str]:
    from src.config import get_config

    app = get_config()
    webhook = (getattr(app, "feishu_webhook_url", "") or "").strip()
    if webhook:
        from src.notification_sender.feishu_sender import FeishuSender

        sender = FeishuSender(app)
        return (lambda text: sender.send_to_feishu(text)), "飞书 webhook"

    chat_id = (getattr(app, "feishu_chat_id", "") or "").strip()
    receive_id_type = (getattr(app, "feishu_receive_id_type", "") or "chat_id").strip()
    if not chat_id:
        from src.services.feishu_contact_store import load_contact

        contact = load_contact()
        chat_id = str(contact.get("chat_id") or "").strip()
        receive_id_type = "chat_id"
    if not chat_id:
        return None, "未绑定飞书会话：给机器人发一条消息（自动记住），或设置 FEISHU_CHAT_ID"

    app_id = (getattr(app, "feishu_app_id", "") or "").strip()
    app_secret = (getattr(app, "feishu_app_secret", "") or "").strip()
    if not app_id or not app_secret:
        return None, "飞书 App 凭据缺失（FEISHU_APP_ID / FEISHU_APP_SECRET）"
    try:
        from bot.platforms.feishu_stream import FeishuReplyClient

        client = FeishuReplyClient(app_id, app_secret, getattr(app, "feishu_domain", None))
    except Exception as exc:  # noqa: BLE001 - 构造失败按未绑定处理
        return None, f"飞书发送器初始化失败：{type(exc).__name__}: {exc}"[:200]
    return (
        lambda text: client.send_to_chat(chat_id, text, receive_id_type),
        f"飞书 App Bot（{chat_id[:10]}…）",
    )


def _log_summary(summary: dict, *, dry_run: bool) -> None:
    parts = [
        f"fetched={summary.get('fetched')}",
        f"candidates={summary.get('candidates')}",
        f"evaluated={summary.get('evaluated')}",
    ]
    if dry_run:
        parts.append(f"would_push={summary.get('would_push')}")
    else:
        parts.append(f"pushed={summary.get('pushed')}")
        parts.append(f"failed={summary.get('failed')}")
        parts.append(f"pending_retry={summary.get('pending_retry')}")
    if summary.get("rate_limited"):
        parts.append(f"rate_limited={summary.get('rate_limited')}")
    if summary.get("bootstrapped_skipped"):
        parts.append(f"bootstrapped_skipped={summary.get('bootstrapped_skipped')}")
    if summary.get("error"):
        parts.append(f"error={summary.get('error')}")
    logger.info("[news-flash] %s", " ".join(parts))


def run_once_cli(config: FlashConfig) -> int:
    sender, sender_desc = _build_sender()
    evaluator, evaluator_desc = _build_evaluator(config)
    if sender:
        logger.info("[news-flash] 推送通道：%s", sender_desc)
    else:
        logger.warning("[news-flash] 推送不可用：%s", sender_desc)
    logger.info("[news-flash] 评估方式：%s", evaluator_desc)

    state = load_state()
    try:
        summary = run_once(
            config=config,
            state=state,
            fetch_items=fetch_latest_news,
            evaluate=evaluator,
            send=sender,
        )
    finally:
        save_state(state)
    _log_summary(summary, dry_run=config.dry_run)
    if summary.get("error"):
        return 2 if not summary.get("candidates") else 0
    return 0


def run_replay(config: FlashConfig, hours: int) -> int:
    """补推当天已评估但未推送的高力度条目（重启/断网/绑定前漏推时用）。"""
    sender, sender_desc = _build_sender()
    if not sender and not config.dry_run:
        logger.error("[news-flash] 飞书未绑定：%s", sender_desc)
        return 2
    now = datetime.now()
    payload = load_daily(now.date().isoformat())
    cutoff = now - timedelta(hours=max(1, hours))
    records = []
    for record in payload.get("items") or []:
        evaluation = record.get("evaluation") or {}
        if record.get("pushed_at") or not evaluation.get("important"):
            continue
        if int(evaluation.get("strength") or 0) < config.min_strength:
            continue
        published = parse_published(record.get("published_at"))
        if published and published < cutoff:
            continue
        records.append(record)
    records.sort(key=lambda row: (-int((row.get("evaluation") or {}).get("strength") or 0), str(row.get("published_at") or "")))
    # 同一条消息可能被东财/同花顺各记一次：标题 + 分钟相同只补推一条
    deduped = []
    seen_keys = set()
    for record in records:
        key = (normalize_title(record.get("title")), str(record.get("published_at") or "")[:16])
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(record)
    records = deduped
    if not records:
        logger.info("[news-flash] 近 %sh 没有待补推的达标条目", hours)
        return 0
    state = load_state()
    pushed = 0
    for record in records:
        if not push_allowed(state, now, config):
            logger.warning("[news-flash] 达到推送限流，剩余 %d 条未补推", len(records) - pushed)
            break
        item = {
            "title": record.get("title"),
            "summary": record.get("summary"),
            "published_at": record.get("published_at"),
            "source": record.get("source"),
            "source_label": record.get("source_label"),
            "url": record.get("url"),
        }
        message = format_message(item, record.get("evaluation") or {})
        if config.dry_run:
            print(message)
            print("---")
            continue
        if not sender(message):
            logger.error("[news-flash] 补推失败：%s", record.get("title"))
            break
        stamp = now.isoformat(timespec="seconds")
        record["pushed_at"] = stamp
        state.setdefault("pushes", []).append(stamp)
        pushed += 1
    if config.dry_run:
        logger.info("[news-flash] 预演补推：%d 条（未发送）", len(records))
        return 0
    save_state(state)
    append_daily(now.date().isoformat(), records)
    logger.info("[news-flash] 补推完成：%d 条（%s）", pushed, sender_desc)
    return 0


def run_loop(config: FlashConfig) -> int:
    logger.info(
        "[news-flash] 常驻轮询：每 %ss，活跃时段 %s，推送阈值 %s/5，来源 %s",
        config.interval_seconds,
        config.active_hours,
        config.min_strength,
        ",".join(config.sources),
    )
    sender, sender_desc = _build_sender()
    if sender:
        logger.info("[news-flash] 推送通道：%s", sender_desc)
    else:
        logger.warning("[news-flash] 推送不可用：%s", sender_desc)
    evaluator, evaluator_desc = _build_evaluator(config)
    logger.info("[news-flash] 评估方式：%s", evaluator_desc)
    state = load_state()
    while True:
        now = datetime.now()
        if not in_active_window(now, config):
            time_module.sleep(60)
            continue
        # 启动时可能还没绑定飞书会话；每轮重试一次，用户给机器人发消息后无需重启服务
        if sender is None:
            sender, sender_desc = _build_sender()
            if sender:
                logger.info("[news-flash] 推送通道已就绪：%s", sender_desc)
        try:
            summary = run_once(
                config=config,
                state=state,
                fetch_items=fetch_latest_news,
                evaluate=evaluator,
                send=sender,
            )
            save_state(state)
            if summary.get("fetched") or summary.get("error"):
                _log_summary(summary, dry_run=config.dry_run)
        except KeyboardInterrupt:
            raise
        except Exception:  # noqa: BLE001 - 单轮异常不能让常驻进程退出
            logger.exception("[news-flash] 本轮失败，继续下一轮")
            save_state(state)
        time_module.sleep(max(30, config.interval_seconds))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="政策/产业快讯实时解读与飞书推送")
    parser.add_argument("--once", action="store_true", help="只跑一轮（默认）")
    parser.add_argument("--loop", action="store_true", help="常驻轮询（尊重活跃时段）")
    parser.add_argument("--dry-run", action="store_true", help="只评估不推送")
    parser.add_argument("--no-llm", action="store_true", help="不调用 LLM，只打印候选数量")
    parser.add_argument("--interval", type=int, default=None, help="轮询间隔秒数（默认取 NEWS_FLASH_INTERVAL_SECONDS）")
    parser.add_argument("--min-strength", type=int, default=None, help="推送力度阈值 1-5")
    parser.add_argument("--max-items", type=int, default=None, help="每轮最多评估多少条")
    parser.add_argument("--sources", default=None, help="来源：eastmoney,ths[,sina]")
    parser.add_argument("--test-feishu", action="store_true", help="只发一条测试消息，验证飞书绑定")
    parser.add_argument("--replay", action="store_true", help="补推当天已评估但未推送的达标条目")
    parser.add_argument("--replay-hours", type=int, default=6, help="补推最近多少小时（默认 6）")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    config = FlashConfig.from_env()
    if args.interval:
        config.interval_seconds = max(30, int(args.interval))
    if args.min_strength:
        config.min_strength = min(5, max(1, int(args.min_strength)))
    if args.max_items:
        config.max_items = max(1, int(args.max_items))
    if args.sources:
        config.sources = tuple(part.strip() for part in str(args.sources).split(",") if part.strip())
    if args.dry_run:
        config.dry_run = True

    if args.replay:
        return run_replay(config, args.replay_hours)

    if args.test_feishu:
        sender, sender_desc = _build_sender()
        if not sender:
            logger.error("[news-flash] 飞书未绑定：%s", sender_desc)
            return 2
        ok = sender("政策快讯推送测试：绑定正常。")
        logger.info("[news-flash] 测试消息发送%s（%s）", "成功" if ok else "失败", sender_desc)
        return 0 if ok else 1

    if args.loop and not config.enabled:
        logger.info("[news-flash] NEWS_FLASH_ENABLED=false，常驻轮询不启动")
        return 0
    if args.loop:
        try:
            return run_loop(config)
        except KeyboardInterrupt:
            logger.info("[news-flash] 已停止")
            return 0
    return run_once_cli(config)


if __name__ == "__main__":
    raise SystemExit(main())
