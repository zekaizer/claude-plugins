"""JSON Schemas for agent outputs."""


def _obj(required, **props):
    return {"type": "object", "required": list(required), "properties": props}


def _arr(items):
    return {"type": "array", "items": items}


S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}

KINDS = ("decision", "blocker", "status", "question", "request", "commitment")

URLS = _arr(_obj(["ref", "url"], ref=S, url=S))

CHECK = _obj(["providers"], providers=_arr(_obj(["name", "reachable"], name=S, reachable=B, fresh_until=S)))

DISCOVER = _obj(
    ["active_units", "new_issues", "covered"],
    active_units=_arr(_obj(["unit"], unit=S, title=S)),
    link_hints=_arr(_obj(["unit", "issue", "via"], unit=S, issue=S, via={"enum": ["anchor", "judgment"]}, reason=S)),
    new_issues=_arr(_obj(["title", "units"], title=S, summary=S, units=_arr(S), anchors=_arr(S))),
    reopen=_arr(_obj(["issue"], issue=S, reason=S)),
    requests=_arr(_obj(["unit", "title", "ts"], unit=S, title=S, ts=S)),
    urls=URLS,
    covered=_arr(S),
)

TRACK = _obj(
    ["facts", "current_state", "covered"],
    facts=_arr(_obj(["unit", "message_id", "kind", "text", "ts"], unit=S, message_id=S, kind={"enum": list(KINDS)}, text=S, ts=S)),
    current_state=S, waiting_on_me=I, waiting_on_others=I, blocked=B, next_due=S,
    links=_arr(_obj(["unit", "via"], unit=S, title=S, via={"enum": ["anchor", "judgment"]}, reason=S)),
    anchors=_arr(_obj(["anchor"], anchor=S, reason=S)),
    close=_obj(["met"], met=B, reason=S),
    urls=URLS,
    covered=_arr(S),
)

CLOSE = _obj(["summary"], summary=S)
SUMMARY = _obj(
    ["actions", "changes"],
    actions=_arr(_obj(["issue", "do"], issue=S, do=S)),
    changes=_arr(_obj(["issue", "text"], issue=S, text=S)),
)
