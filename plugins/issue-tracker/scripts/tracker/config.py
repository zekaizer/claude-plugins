"""config.toml loading with defaults."""
import tomllib
from zoneinfo import ZoneInfo

DEFAULTS = {
    "language": "ko",
    "timezone": "Asia/Seoul",
    "claude": {"bin": "claude", "model": "", "fallback_models": [], "args": [], "env": {}},
    "vault": {
        "mode": "dir", "path": "", "tracker_dir": "Tracker", "guide": "guides/vault.md", "tools": [],
        "modified_key": "modified", "modified_format": "%Y-%m-%d %H:%M",
    },
    "schedule": {"days": ["mon", "tue", "wed", "thu", "fri"], "time": "06:30"},
    "limits": {
        "new_issue_cap": 5, "overlap_hours": 6,
        "backfill_days": 14, "window_chunk_hours": 336, "close_idle_days": 14, "stale_hours": 12,
        "instructions_max_chars": 2000, "max_turns": 40, "call_timeout_min": 15, "migrate_cap": 5,
    },
    "providers": [],
    "exclude": {"units": [], "people": [], "keywords": []},
}

LABELS = {
    "ko": {
        "state": "현재 상태", "timeline": "타임라인", "closing": "종료 요약", "memo": "메모",
        "instructions": "지침.md", "guide_note": "사용법.md",
        "source": "원문", "none": "없음", "daily_title": "이슈 트래커", "summary": "핵심 요약",
        "actions": "오늘 할 일", "watch": "지켜볼 것", "f_due": "기한까지 {}일", "f_blocked": "블로커 {}일",
        "f_me": "나를 기다림 {}", "f_others": "남을 기다림 {}", "f_quiet": "무소식 {}일",
        "metrics": "지표", "changes": "이슈별 변화", "untracked": "추적하지 않음", "ops": "운영",
        "col_issue": "이슈", "col_status": "상태", "col_quiet": "무소식(일)", "col_blocked": "블로커(일)",
        "col_me": "나를 기다림", "col_others": "남을 기다림", "col_due": "기한까지(일)",
        "incomplete": "결과 불완전", "summary_failed": "요약 생성 실패", "new_link": "새로 연결됨",
        "e_new": "새 이슈", "e_closed": "종료", "e_reopened": "재개", "e_paused": "일시 중지", "e_dropped": "추적 안 함", "e_expired": "보류",
        "idle": "{days}일간 무소식", "language_name": "Korean",
    },
    "en": {
        "state": "Current state", "timeline": "Timeline", "closing": "Closing summary", "memo": "Memo",
        "instructions": "Instructions.md", "guide_note": "Guide.md",
        "source": "source", "none": "None", "daily_title": "Issue tracker", "summary": "Summary",
        "actions": "Do today", "watch": "Watch", "f_due": "due in {}d", "f_blocked": "blocked {}d",
        "f_me": "waiting on me {}", "f_others": "waiting on others {}", "f_quiet": "quiet {}d",
        "metrics": "Metrics", "changes": "Changes by issue", "untracked": "Not tracked", "ops": "Operations",
        "col_issue": "Issue", "col_status": "Status", "col_quiet": "Quiet (d)", "col_blocked": "Blocked (d)",
        "col_me": "Waiting on me", "col_others": "Waiting on others", "col_due": "Due in (d)",
        "incomplete": "Results incomplete", "summary_failed": "Summary failed", "new_link": "newly linked",
        "e_new": "new", "e_closed": "closed", "e_reopened": "reopened", "e_paused": "paused", "e_dropped": "dropped", "e_expired": "set aside",
        "idle": "quiet for {days} days", "language_name": "English",
    },
}

STATUSES = ("active", "paused", "closed", "dropped", "expired", "candidate")  # candidate: only in notes from versions that asked
CAPABILITIES = ("freshness", "search", "thread", "list_active")


def _merge(base, over):
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def load(path):
    """Parse and validate config.toml. Raises ValueError naming the offending key."""
    with open(path, "rb") as f:
        cfg = _merge(DEFAULTS, tomllib.load(f))
    if cfg["language"] not in LABELS:
        raise ValueError(f"language must be one of {sorted(LABELS)}")
    ZoneInfo(cfg["timezone"])
    for key, value in cfg["limits"].items():
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"limits.{key} must be an integer")
    fb = cfg["claude"]["fallback_models"]
    if not isinstance(fb, list) or not all(isinstance(m, str) and m and "," not in m for m in fb):
        raise ValueError("claude.fallback_models must be a list of model names")
    v = cfg["vault"]
    if v["mode"] not in ("dir", "agent"):
        raise ValueError('vault.mode must be "dir" or "agent"')
    if v["mode"] == "dir" and not v["path"]:
        raise ValueError("vault.path is required when vault.mode is dir")
    if v["mode"] == "agent" and not v["tools"]:
        raise ValueError("vault.tools is required when vault.mode is agent")
    names = set()
    for p in cfg["providers"]:
        for key in ("name", "guide", "tools"):
            if not p.get(key):
                raise ValueError(f"providers entry is missing {key}")
        if ":" in p["name"] or "/" in p["name"] or p["name"] in names:
            raise ValueError(f"provider name {p['name']!r} must be unique and contain no ':' or '/'")
        names.add(p["name"])
        p.setdefault("capabilities", list(CAPABILITIES))
        p.setdefault("self_ids", [])
        p.setdefault("link_template", "")
        bad = set(p["capabilities"]) - set(CAPABILITIES)
        if bad:
            raise ValueError(f"provider {p['name']}: unknown capabilities {sorted(bad)}")
    cfg["labels"] = LABELS[cfg["language"]]
    return cfg
