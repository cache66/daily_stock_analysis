# -*- coding: utf-8 -*-
"""每日复盘重要事件：同日归并、盘中/盘后分开、历史日期不串数据。"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from src.services import market_event_service as service


def _write(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _flash_item(title: str, published_at: str, *, strength: int = 3, important: bool = True,
                category: str = "产业", sectors=None, stocks=None) -> dict:
    return {
        "title": title,
        "summary": f"{title}；电子布、覆铜板等产业链公司回应价格变化。" if "电子布" in title or "覆铜板" in title
        else f"{title}；相关方案和上市平台归属仍待披露。",
        "published_at": published_at,
        "source": "eastmoney",
        "source_label": "东财快讯",
        "url": f"https://example.org/{published_at.replace(':', '').replace(' ', '-')}",
        "evaluation": {
            "important": important,
            "category": category,
            "strength": strength,
            "horizon": "短期",
            "thesis": "测试事件",
            "sectors": sectors or [],
            "stocks": stocks or [],
            "risk": "测试风险",
        },
    }


def _review(as_of: str = "2026-12-02") -> dict:
    return {
        "as_of": as_of,
        "status": "ok",
        "limit_up": [],
        "broken": [{
            "code": "603256", "name": "宏和科技", "change_pct": 6.06,
            "first_seal": "13:35:01", "industry": "玻璃玻纤",
        }],
        "sectors": [],
        "pool_index": {"603256": {"kind": "broken", "first_seal": "13:35:01"}},
    }


@pytest.fixture()
def caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    flash = tmp_path / "flash_20261202.json"
    market = tmp_path / "news_20261202.json"
    _write(flash, {
        "date": "2026-12-02",
        "items": [
            _flash_item(
                "国务院国资委：组建中国特种化工集团有限公司",
                "2026-12-02 15:05:08", strength=5, category="政策", sectors=["特种化工"],
            ),
            _flash_item(
                "国务院国资委央企名录更新：新央企中国特种化工集团位列第十",
                "2026-12-02 16:18:48", strength=3, category="政策", sectors=["特种化工"],
            ),
            _flash_item(
                "电子布12月涨价落地，薄布涨幅远超厚布，产业链上市公司回应",
                "2026-12-02 13:04:00", strength=4,
                sectors=["电子布", "覆铜板"], stocks=[{"code": "603256", "name": "宏和科技", "reason": "电子布"}],
            ),
            _flash_item(
                "覆铜板指数盘中大涨超6% 多家产业链上市公司回应",
                "2026-12-02 19:31:18", strength=3,
                sectors=["覆铜板"], stocks=[{"code": "600183", "name": "生益科技", "reason": "覆铜板"}],
            ),
            _flash_item(
                "某化工品涨价，行业供需偏紧",
                "2026-12-02 10:00:00", strength=1, important=False, category="产业",
            ),
        ],
    })
    _write(market, {
        "as_of": "2026-12-02",
        "status": "ok",
        "items": [
            {
                "title": "商务部：对某化工品实施出口管制",
                "summary": "出口管制方案发布。",
                "published_at": "2026-12-02 11:00:00",
                "source_label": "晚间市场快讯",
                "url": "https://example.org/market",
            },
        ],
    })
    monkeypatch.setattr(service, "daily_path", lambda as_of: flash if as_of == "2026-12-02" else tmp_path / "missing-flash.json")
    monkeypatch.setattr(service, "cache_path", lambda as_of: market if as_of == "2026-12-02" else tmp_path / "missing-market.json")
    return {"flash": flash, "market": market}


def test_exact_sector_quote_is_not_reported_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.services import market_review_service

    monkeypatch.setattr(
        market_review_service, "board_quote",
        lambda as_of, industry: {"change_pct": 2.41} if industry == "化学制药" else None,
    )
    review = {
        "as_of": "2026-11-30", "status": "ok", "limit_up": [], "broken": [],
        "pool_index": {}, "sector_counts": {"化学制药": {"limit_up": 2, "broken": 1}},
    }
    row = {"title": "药品集采", "summary": "", "evaluation": {"sectors": ["化学制药"]}}
    context = service._market_context(review, "2026-11-30", [], [row])

    assert context["sectors"][0]["board_change"] == 2.41
    assert context["sectors"][0]["limit_up"] == 2
    assert context["sectors"][0]["broken"] == 1
    assert "化学制药 +2.41%" in context["note"]
    assert "字段完整" in context["note"]


def test_board_quote_does_not_use_prefix_match(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.services import market_review_service

    quotes = {"综合": {"change_pct": 1.65}, "物流": {"change_pct": 2.18}}
    monkeypatch.setattr(market_review_service, "_load_board_cache", lambda as_of: {"quotes": quotes})
    monkeypatch.setattr(market_review_service, "_load_board_alias", lambda: {})

    assert market_review_service.board_quote("2026-11-30", "综合") == quotes["综合"]
    assert market_review_service.board_quote("2026-11-30", "综合交通枢纽") is None
    assert market_review_service.board_quote("2026-11-30", "物流园区") is None


def test_reviewed_board_change_is_not_reported_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.services import market_review_service

    monkeypatch.setattr(market_review_service, "board_quote", lambda as_of, industry: None)
    review = {
        "as_of": "2026-11-30", "status": "ok", "limit_up": [], "broken": [],
        "pool_index": {},
        "sectors": [{"industry": "化学制药", "board_change": 2.41, "limit_up": 2, "broken": 1}],
    }
    row = {"title": "药品集采", "summary": "", "evaluation": {"sectors": ["化学制药"]}}
    context = service._market_context(review, "2026-11-30", [], [row])

    assert context["sectors"][0]["board_change"] == 2.41
    assert "化学制药 +2.41%" in context["note"]


def test_low_value_liquidity_and_overseas_forecast_filtered() -> None:
    assert service._is_low_value_event("央行：12月4日将开展8000亿元买断式逆回购操作")
    assert service._is_low_value_event("BNEF：2026年全球电池价格多年来首次上涨 行业走向成熟")
    assert not service._is_low_value_event("教育领域顶层规划出炉 12只教育股有望受益")


def test_education_direction_maps_to_education_sector(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.services import market_review_service

    monkeypatch.setattr(market_review_service, "board_quote", lambda as_of, industry: {"change_pct": 1.34} if industry == "教育" else None)
    review = {
        "as_of": "2026-12-03", "status": "ok", "limit_up": [], "broken": [], "pool_index": {},
        "sector_counts": {"教育": {"limit_up": 1, "broken": 0}},
    }
    row = {"title": "教育规划", "summary": "", "evaluation": {"sectors": ["基础教育", "教育信息化", "职业教育"]}}
    context = service._market_context(review, "2026-12-03", [], [row])

    assert len(context["sectors"]) == 1
    assert context["sectors"][0]["industry"] == "教育"
    assert "教育 +1.34%" in context["note"]


def test_chemical_organization_direction_is_structural_not_sector_wide_benefit() -> None:
    row = {
        "title": "国务院国资委：组建中国特种化工集团有限公司",
        "summary": "经国务院批准，组建中国特种化工集团有限公司。",
        "evaluation": {"sectors": ["特种化工", "央企重组"], "horizon": "中期"},
    }
    direction = service._direction("organization", [row], "policy")

    assert "结构性偏利好" in direction["summary"]
    assert "特种化工" in direction["summary"]
    assert "不等于资产注入" in direction["limits"]
    assert "全行业涨价" not in direction["summary"]


def test_hot_theme_drops_price_action_headlines(
    caches, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """纯盘面异动/涨停标题只是行情播报，不聚合为题材热点。"""
    news_dir = tmp_path / "company_news_action_only"
    news_dir.mkdir()
    items = [
        ("300258", "人形机器人概念走强！300258，20cm涨停！", "12月14日，人形机器人概念股大涨，截至收盘精锻科技20cm涨停。"),
        ("603119", "浙江荣泰，急拉涨停！人形机器人概念爆发", "12月14日早盘，人形机器人概念爆发，浙江荣泰快速拉升涨停。"),
        ("603158", "603448、603158，尾盘涨停！两大产业链股，全线爆发！", "汽车零部件等板块纷纷放量上攻，天博智能、腾龙股份临近收盘涨停。"),
        ("603448", "603448、603158，尾盘涨停！两大产业链股，全线爆发！", "汽车零部件等板块纷纷放量上攻，天博智能、腾龙股份临近收盘涨停。"),
    ]
    for code, title, summary in items:
        _write(news_dir / f"{code}.json", {
            "code": code, "as_of": "2026-12-02", "status": "ok",
            "items": [{
                "title": title, "summary": summary, "date": "2026-12-02",
                "published_at": "2026-12-02 13:09:00", "source": "证券时报网",
                "url": "https://example.org/action",
            }],
        })
    monkeypatch.setattr(service, "COMPANY_NEWS_DIR", news_dir)

    result = service.build_market_events("2026-12-02", review=_review(), limit=2)

    assert result["hot_themes"] == []
    assert "没有带可核事件词" in result["hot_theme_note"]
    assert service._theme_identity("603448、603158，尾盘涨停！两大产业链股，全线爆发！").startswith("headline:")


def test_ministry_name_does_not_trigger_education_direction() -> None:
    row = {
        "title": "国产康复机器人企业订单排到明年3月 养老科技市场有望爆发",
        "summary": (
            "国家发展改革委、民政部、国家卫生健康委、教育部四部门联合印发"
            "《“一老一小”服务体系建设实施方案》，鼓励发展适合养老场景的服务机器人。"
        ),
        "evaluation": {
            "sectors": ["养老科技", "康复机器人", "智能穿戴"],
            "horizon": "中期",
            "thesis": "四部门方案支持养老科技，康复机器人订单高增",
        },
    }
    direction = service._direction("policy", [row], "政策")
    assert "教育" not in direction["summary"]
    assert "养老科技" in direction["summary"]
    assert "康复机器人" in direction["summary"]


def test_education_policy_direction_names_education_sectors() -> None:
    row = {
        "title": "教育领域顶层规划出炉 12只教育股有望受益",
        "summary": "中办、国办印发《关于深入推进基础教育高质量发展的意见》。",
        "evaluation": {"sectors": ["基础教育", "教育信息化"], "horizon": "中期"},
    }
    direction = service._direction("policy", [row], "政策")

    assert "偏利好" in direction["summary"]
    assert "教育" in direction["summary"]
    assert "不等于短期订单" in direction["limits"]


def test_routine_and_research_events_do_not_pass_major_gate() -> None:
    assert service._is_low_value_event("12月2日投资避雷针：多只连板股停牌核查")
    assert service._is_low_value_event("工信部：五部门联合开展制造业中试验证需求征集工作")
    assert service._major_tier([
        {"title": "部分腿式机器人实施出口管制", "summary": "", "evaluation": {"strength": 3}}
    ], "other", 3) == 0
    assert service._major_tier([
        {"title": "国务院国资委：组建中国特种化工集团有限公司", "summary": "经国务院批准。", "evaluation": {"strength": 5}}
    ], "organization", 5) == 3


def test_same_policy_notice_merges_by_program_or_action() -> None:
    smart = [
        {"title": "工信部：组织开展“智赋万企”人工智能赋能中小企业全国行活动", "summary": "发布“智赋万企”通知"},
        {"title": "工信部：鼓励地方建设人工智能创业孵化载体", "summary": "工信部办公厅发布关于开展“智赋万企”人工智能赋能中小企业全国行活动的通知"},
        {"title": "工信部：鼓励服务商培育“小快轻准”产品", "summary": "工信部办公厅发布关于开展“智赋万企”人工智能赋能中小企业全国行活动的通知"},
    ]
    visa = [
        {"title": "外交部：中方决定将对法国等49国单方面免签政策延长至2028年12月31日", "summary": "49国免签延长"},
        {"title": "外交部发布关于延长单方面免签政策的通知", "summary": "对法国等49国单方面免签政策延期至2028年12月31日"},
    ]
    assert len({service._identity(row, "policy")[0] for row in smart}) == 1
    assert len({service._identity(row, "policy")[0] for row in visa}) == 1
    gallium = service._identity({"title": "商务部：对镓实施出口管制", "summary": ""}, "policy")[0]
    drone = service._identity({"title": "商务部：对商用无人机实施出口管制", "summary": ""}, "policy")[0]
    assert gallium != drone


def test_session_labels_do_not_call_pre_market_or_lunch_intraday() -> None:
    assert service._session(datetime.fromisoformat("2026-12-03 07:49:00")) == "盘前发布"
    assert service._session(datetime.fromisoformat("2026-12-02 10:00:00")) == "交易时段"
    assert service._session(datetime.fromisoformat("2026-12-02 12:46:00")) == "午间休市"
    assert service._session(datetime.fromisoformat("2026-12-02 12:45:00")) == "午间休市"
    assert service._session(datetime.fromisoformat("2026-12-02 15:05:00")) == "盘后发布"


def test_organization_wording_is_not_upgraded_to_confirmed() -> None:
    proposed = service._impact("organization", "拟组建中国示例集团，方案尚未获批")
    assert proposed[3] == "proposed"
    assert "拟组建" in proposed[0]
    assert "已确认" not in proposed[0]

    denied = service._impact("organization", "中国示例集团否认组建传闻")
    assert denied[3] == "denied"
    assert "否认" in denied[0]

    confirmed = service._impact("organization", "中国示例集团已正式组建")
    assert confirmed[3] == "confirmed"
    assert "已完成组建" in confirmed[0]

    announced = service._impact("organization", "国务院国资委：组建中国示例集团")
    assert announced[3] == "announced"
    assert "已确认" not in announced[0]

    approved = service._organization_facts([
        {"title": "国务院国资委：组建中国示例集团", "summary": "经国务院批准，组建中国示例集团。"}
    ])
    assert approved["group"] == "confirmed"

    mixed = service._organization_facts([
        {"title": "国资委批准组建中国示例集团", "summary": "公司否认资产注入传闻。"}
    ])
    assert mixed["group"] == "confirmed"
    assert mixed["listing"] == "denied"
    impact = service._impact("organization", [
        {"title": "国资委批准组建中国示例集团", "summary": "公司否认资产注入传闻。"}
    ])[0]
    assert "上市公司已否认资产注入" in impact
    assert "组织设立和上市公司关系均未成立" not in impact

    no_comment = service._organization_facts([
        {"title": "中国示例集团组建", "summary": "公司对资产注入不予置评。"}
    ])
    assert no_comment["listing"] == "no_comment"


def test_module_imports_without_scripts_package() -> None:
    """Docker 镜像不复制 scripts/；运行时模块必须能独立导入。"""
    code = (
        "import sys; sys.modules['scripts'] = None; "
        "import src.services.market_event_service as m; "
        "print(m.DEFAULT_EVENT_LIMIT)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "3"


def test_same_subject_merges_into_one_policy_card(caches) -> None:
    result = service.build_market_events("2026-12-02", review=_review(), watch_codes=["600183"])

    cards = [item for item in result["items"] if "特种化工" in item["title"]]
    assert len(cards) == 1
    card = cards[0]
    assert card["category"] == "政策"
    assert card["first_published_at"] == "2026-12-02 15:05:08"
    assert len(card["sources"]) == 2
    assert card["after_close"] is True
    assert card["has_intraday"] is False
    assert card["has_after_close"] is True
    assert card["stock_clues"] == []
    assert "不用于解释当天涨跌" in card["observation"]


def test_electronic_cloth_card_keeps_intraday_and_after_close_apart(caches) -> None:
    result = service.build_market_events("2026-12-02", review=_review(), watch_codes=["600183", "603256"])

    card = next(item for item in result["items"] if "电子布12月涨价" in item["title"])
    assert card["after_close"] is False
    assert card["has_intraday"] is True
    assert card["has_after_close"] is True
    assert [source["after_close"] for source in card["sources"]] == [False, True]
    assert "盘后发布" in card["observation"]
    assert card["market"]["stocks"][0]["code"] == "603256"
    assert card["market"]["stocks"][0]["kind"] == "broken"
    assert card["market"]["stocks"][0]["first_seal"] == "13:35:01"
    # 没有同名行业行情时明确写「无同口径数据」，不拿整个化工板块代替。
    assert card["market"]["sectors"] == []
    assert "无同口径板块数据" in card["market"]["note"]


def test_unpushed_but_major_policy_is_not_dropped(caches) -> None:
    payload = json.loads(caches["flash"].read_text(encoding="utf-8"))
    payload["items"].append(_flash_item(
        "国务院：发布某产业十五五规划",
        "2026-12-02 09:10:00", strength=4, important=False, category="政策", sectors=["某产业"],
    ))
    caches["flash"].write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    result = service.build_market_events("2026-12-02", review=_review(), limit=10)

    titles = [item["title"] for item in result["items"]]
    assert any("某产业十五五规划" in title for title in titles)
    assert not any("某化工品涨价" in title for title in titles)


def test_hot_theme_cluster_surfaces_unconfirmed_rumor(
    caches, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """用户口径（2026-12-11）：DeepSeek 上市/估值这类消息即使未证实，也值得作为题材线索展示。"""
    news_dir = tmp_path / "company_news"
    news_dir.mkdir()
    title = "DeepSeek冲刺万亿估值、6只概念股涨停，成色几何？"
    for code in ("600797", "000818", "001230"):
        _write(news_dir / f"{code}.json", {
            "code": code, "as_of": "2026-12-02", "status": "ok",
            "items": [{
                "title": title,
                "summary": "消息称DeepSeek拟上市，估值引发市场关注。",
                "date": "2026-12-02", "published_at": "2026-12-02 13:09:00",
                "source": "第一财经", "url": "https://example.org/deepseek",
            }],
        })
    _write(news_dir / "600000.json", {
        "code": "600000", "as_of": "2026-12-02", "status": "ok",
        "items": [{
            "title": "存储芯片概念下跌2.49%，27股主力资金净流出超亿元",
            "summary": "", "date": "2026-12-02", "published_at": "2026-12-02 17:42:00",
            "source": "证券时报网", "url": None,
        }],
    })
    monkeypatch.setattr(service, "COMPANY_NEWS_DIR", news_dir)

    result = service.build_market_events("2026-12-02", review=_review(), limit=2)

    hot = result["hot_themes"]
    assert len(hot) == 1, "例行板块涨跌幅稿不能混进题材热点"
    card = hot[0]
    assert card["category"] == "题材"
    assert card["fact_status"] == "reported"
    assert card["fact_status_label"] == "题材传闻"
    assert "借题发挥" in card["impact"]
    assert {clue["code"] for clue in card["stock_clues"]} == {"600797", "000818", "001230"}
    assert all("非受益确认" in clue["reason"] for clue in card["stock_clues"])


def test_bad_url_and_bad_archive_do_not_break_page(caches, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.loads(caches["flash"].read_text(encoding="utf-8"))
    payload["items"][0]["url"] = "https://[not-valid"
    caches["flash"].write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(service, "EVENT_ARCHIVE_DIR", tmp_path / "events")
    archive = service._archive_path("2026-12-02")
    archive.parent.mkdir(parents=True)
    archive.write_text("[]", encoding="utf-8")

    result = service.build_market_events("2026-12-02", review=_review(), persist=True)

    assert result["items"]
    assert all(source["url"] is None for item in result["items"] for source in item["sources"] if source["published_at"] == "2026-12-02 15:05:08")


def test_historical_replay_does_not_fabricate_first_seen(caches, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "EVENT_ARCHIVE_DIR", tmp_path / "empty-events")
    result = service.build_market_events("2026-12-02", review=_review(), persist=False)

    assert result["items"]
    assert all("first_seen_at" not in item for item in result["items"])
    assert all("mapping_basis" not in item for item in result["items"])


def test_archived_major_event_survives_flash_cache_rotation(caches, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "EVENT_ARCHIVE_DIR", tmp_path / "events")
    first = service.build_market_events("2026-12-02", review=_review(), persist=True)
    assert any("特种化工" in item["title"] for item in first["items"])

    payload = json.loads(caches["flash"].read_text(encoding="utf-8"))
    payload["items"] = [item for item in payload["items"] if "特种化工" not in item["title"]]
    caches["flash"].write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    second = service.build_market_events("2026-12-02", review=_review(), persist=False)
    assert any("特种化工" in item["title"] for item in second["items"])


def test_event_archive_keeps_first_seen_and_mapping(caches, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "EVENT_ARCHIVE_DIR", tmp_path / "events")
    first = service.build_market_events("2026-12-02", review=_review(), persist=True)
    card = next(item for item in first["items"] if "特种化工" in item["title"])
    archive_path = service._archive_path("2026-12-02")
    assert archive_path.is_file()
    payload = json.loads(archive_path.read_text(encoding="utf-8"))
    event_id = card["id"]
    payload["events"][event_id]["first_seen_at"] = "2026-12-02T12:00:00"
    payload["events"][event_id]["mapping_basis"]["impact"] = "首次生成时的旧映射"
    archive_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    second = service.build_market_events("2026-12-02", review=_review(), persist=True)
    card2 = next(item for item in second["items"] if "特种化工" in item["title"])
    assert card2["first_seen_at"] == "2026-12-02T12:00:00"
    assert card2["mapping_basis"]["impact"] == "首次生成时的旧映射"


def test_historical_date_does_not_read_other_day_cache(
    caches, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(service, "EVENT_ARCHIVE_DIR", tmp_path / "empty-events")
    result = service.build_market_events("2026-12-01", review=_review("2026-12-01"))

    assert result["status"] == "pending"
    assert result["items"] == []
    assert all(source["status"] == "missing" for source in result["coverage"])
    assert "未覆盖" not in (result["reason"] or "")  # reason 由 UI 负责展示，不伪造“无大事”
