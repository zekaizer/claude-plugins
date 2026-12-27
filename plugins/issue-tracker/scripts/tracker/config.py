"""config.toml loading with defaults."""
import tomllib
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

RETRIES, RETRY_MIN = 3, 15  # how often and how far apart systemd starts a failed run again; the daily note names both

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
        "instructions": "지침.md", "guide_note": "사용법.md", "source": "원문", "none": "없음", "daily_title": "이슈 트래커",
        "actions": "오늘 할 일", "changes": "바뀐 것", "problems": "처리하지 못한 것",
        "due_in": "{}일 남음", "due_today": "오늘까지", "due_hour": "오늘 {}까지", "due_late": "{}일 지남",
        "linked": "함께 묶은 것: {}", "thread": "{} 스레드", "also": "그 밖에 바뀐 것 {}건", "also_do": "그 밖에 할 일 {}건", "unanswered": "오래 답하지 않은 일 {}건", "chores": "잡무 {}건", "chores_due": "잡무 {}건 ({} {}건)", "due_by": "{}까지", "more": "외 {}건", "untracked": "보았지만 추적하지 않는 것", "told_above": "위의 할 일에 적은 것뿐",
        "e_new": "새 이슈", "e_closed": "종료", "e_reopened": "재개", "e_paused": "일시 중지", "e_dropped": "추적 안 함", "e_expired": "보류", "e_late": "약속한 기한 지남",
        "why": {"schedule": "일정 위험", "fault": "장애·재발", "blocking": "다른 사람의 일이 막힘", "direction": "방향 결정"},
        "idle": "{days}일 동안 새 소식이 없음", "language_name": "Korean",
        "style": 'Call the user "나", never "사용자" and never by account name or address. End every sentence in the plain style (-다), including what the user has to do ("김도윤에게 로그를 보낸다").',
        "n_no_providers": "읽을 메시지 출처가 없습니다. `/issue-tracker:setup`으로 추가하세요.",
        "n_check": "메시지 출처를 확인하지 못해 새 소식을 읽지 못했습니다. 다음 실행에서 이어서 읽습니다.",
        "n_retry": "소식을 하나도 읽지 못한 예약 실행은 {}분 간격으로 {}번까지 다시 합니다. 그 뒤에도 이 줄이 남아 있으면 `/issue-tracker:doctor`로 원인을 확인하세요.",
        "n_unreachable": "{}에 연결하지 못해 그쪽의 새 소식을 읽지 못했습니다. 다시 연결되면 빠진 부분부터 읽습니다.",
        "n_stale": "{}에 {} 이후로 들어온 것이 없습니다. 수집이 멈췄다면 빠진 소식이 있을 수 있습니다.",
        "n_discover": "새 이슈를 찾는 작업이 실패했습니다. 새로 생긴 일이 이 노트에 없을 수 있고, 다음 실행에서 다시 찾습니다.",
        "n_partial": "새 메시지를 다 읽지 못해 빠진 소식이 있을 수 있습니다. 다음 실행에서 다시 읽습니다.",
        "n_track": "{}의 새 소식을 읽지 못했습니다. 다음 실행에서 다시 읽습니다.",
        "n_unread": "{}의 스레드 가운데 여러 번 이어서 끝까지 읽지 못한 것이 있습니다. 출처에서 지워진 스레드라면 이슈 노트의 `threads`에서 지우세요. 그 스레드에서 나온 타임라인 줄도 함께 지워집니다.",
        "n_summary": "할 일과 바뀐 것을 요약하지 못해 기록된 문장을 그대로 실었습니다.",
        "n_write": "{} 노트를 저장하지 못했습니다. 다음 실행에서 다시 저장합니다. 반복되면 볼트에 쓸 수 있는지 확인하세요.",
        "n_no_issue": "{} 노트에는 속성이 없어 이슈로 읽지 않았습니다. 이슈가 아니면 `Issues/` 밖으로 옮기고, 이슈로 추적하려면 `title` 속성을 넣으세요.",
        "n_broken": "{} 노트의 속성 부분이 깨져 이 이슈의 소식을 읽지 못했습니다. 노트가 `---` 줄로 시작하고 속성이 `---` 줄로 끝나게 고치면 다음 실행에서 이어서 읽습니다.",
        "n_status": "{}의 `status: {}`는 모르는 값이라 이 이슈의 소식을 읽지 못했습니다. `active`, `paused`, `closed`, `dropped` 중 하나로 고치면 다음 실행에서 이어서 읽습니다.",
        "n_copy": "{} 노트는 `id`가 {} 노트와 같아 복사본으로 보고 읽지 않았습니다. 필요 없으면 지우고, 따로 추적하려면 `id` 속성을 지우세요.",
        "n_unreadable": "{} 노트를 읽지 못했습니다. 다음 실행에서 다시 읽습니다. 반복되면 UTF-8 텍스트 파일인지, 읽기 권한이 있는지 확인하세요.",
        "n_due": "{}의 `due: {}`는 날짜로 읽을 수 없어 반영하지 않았습니다. 연도까지 `YYYY-MM-DD`로 적으세요.",
        "n_threads": "{}의 `threads`에 적은 {}는 어느 스레드인지 알 수 없어 읽지 않았습니다. 링크나 제목을 `/issue-tracker:update`에 알려 주면 연결합니다.",
        "n_instructions": "{1}가 길어서 앞 {0}자만 읽었습니다. 그 뒤는 반영되지 않으니 줄이세요.",
        "n_guide": "{}에 `guide_version`이 없어 사용자의 노트로 보고 새 사용 안내를 쓰지 않았습니다. 새 안내를 받으려면 그 노트의 이름을 바꾸세요.",
        "n_settled": "승인을 기다리던 후보를 정리했습니다. {}개는 추적하고, {}개는 추적하지 않습니다.",
    },
    "en": {
        "state": "Current state", "timeline": "Timeline", "closing": "Closing summary", "memo": "Memo",
        "instructions": "Instructions.md", "guide_note": "Guide.md", "source": "source", "none": "None", "daily_title": "Issue tracker",
        "actions": "Do today", "changes": "What changed", "problems": "Not completed",
        "due_in": "{} days left", "due_today": "due today", "due_hour": "due today {}", "due_late": "{} days late",
        "linked": "Linked: {}", "thread": "{} thread", "also": "Also changed ({})", "also_do": "Also to do ({})", "unanswered": "Unanswered for long ({})", "chores": "Chores ({})", "chores_due": "Chores ({0}, {2} {1})", "due_by": "due by {}", "more": "and {} more", "untracked": "Seen but not tracked", "told_above": "Only what is told above",
        "e_new": "new", "e_closed": "closed", "e_reopened": "reopened", "e_paused": "paused", "e_dropped": "dropped", "e_expired": "set aside", "e_late": "promised date passed",
        "why": {"schedule": "schedule at risk", "fault": "fault or recurrence", "blocking": "others are blocked", "direction": "direction to decide"},
        "idle": "no news for {days} days", "language_name": "English",
        "style": 'Call the user "you", never "the user" and never by account name or address. Tell what the user has to do as an instruction ("Send Kim the log").',
        "n_no_providers": "There is no message source to read. Add one with `/issue-tracker:setup`.",
        "n_check": "The message sources could not be checked, so no news was read. The next run reads on from where the last one stopped.",
        "n_retry": "A scheduled run that reads nothing is repeated up to {1} times, {0} minutes apart. If this line is still here after that, run `/issue-tracker:doctor` to see why.",
        "n_unreachable": "{} could not be reached, so its latest news was not read. Once it answers, the tracker reads on from where it stopped.",
        "n_stale": "Nothing has come in from {} since {}. If its ingestion has stopped, news may be missing.",
        "n_discover": "The search for new issues failed. Something new may be missing from this note; the next run looks again.",
        "n_partial": "Not all new messages could be read, so something may be missing. The next run reads them again.",
        "n_track": "No news could be read for {}. The next run tries again.",
        "n_unread": "A thread of {} could not be read to the end several runs in a row. If it was deleted at the source, remove it from `threads` in the issue note; its timeline lines go with it.",
        "n_summary": "The to-dos and changes could not be summed up, so they are shown as recorded.",
        "n_write": "{} could not be saved. The next run tries again; if this repeats, check that the vault can be written to.",
        "n_no_issue": "{} has no properties, so it was not read as an issue. Move it out of `Issues/`, or give it a `title` property to have it tracked.",
        "n_broken": "The properties of {} are broken, so no news of this issue was read. Make the note start with a `---` line and its properties end with one, and the next run reads on.",
        "n_status": "`status: {1}` in {0} is not known, so no news of this issue was read. Change it to `active`, `paused`, `closed` or `dropped`, and the next run reads on.",
        "n_copy": "{} has the same `id` as {}, so it was taken for a copy and not read. Delete it, or take its `id` out to have it tracked as an issue of its own.",
        "n_unreadable": "{} could not be read; the next run tries again. If this repeats, check that it is a UTF-8 text file and that it may be read.",
        "n_due": "`due: {1}` in {0} cannot be read as a date and has no effect. Write it with the year, as `YYYY-MM-DD`.",
        "n_threads": "No thread could be made out from {1} under `threads` in {0}, so nothing was read there. Give its link or subject to `/issue-tracker:update` to have it linked.",
        "n_instructions": "Only the first {} characters of {} were read. What follows has no effect, so shorten the note.",
        "n_guide": "{} has no `guide_version`, so it was taken for a note of yours and the new usage guide was not written. Rename it to get the guide.",
        "n_settled": "Candidates waiting for approval were settled: {} are tracked, {} are not.",
    },
}

STATUSES = ("active", "paused", "closed", "dropped", "expired", "candidate")  # candidate: only in notes from versions that asked
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # in date.weekday() order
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
    try:
        ZoneInfo(cfg["timezone"])
    except ZoneInfoNotFoundError:
        raise ValueError(f"timezone is not known: {cfg['timezone']}") from None
    schedule = cfg["schedule"]
    if not isinstance(schedule["days"], list) or not all(d in DAYS for d in schedule["days"]):
        raise ValueError(f"schedule.days must be a list of {', '.join(DAYS)}")
    try:
        datetime.strptime(schedule["time"], "%H:%M")
    except (TypeError, ValueError):
        raise ValueError(f'schedule.time must be a time like "06:30", not {schedule["time"]}') from None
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
        if not isinstance(p.setdefault("rooms", False), bool):
            raise ValueError(f"provider {p['name']}: rooms must be true or false")
        bad = set(p["capabilities"]) - set(CAPABILITIES)
        if bad:
            raise ValueError(f"provider {p['name']}: unknown capabilities {sorted(bad)}")
    cfg["labels"] = LABELS[cfg["language"]]
    return cfg
