"""JSON Schemas for agent outputs."""


def _obj(required, **props):
    return {"type": "object", "required": list(required), "properties": props}


def _arr(items):
    return {"type": "array", "items": items}


S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}

KINDS = ("decision", "blocker", "status", "question", "request", "commitment")

# The user's part in a matter, and what is at stake for the work, the most serious first. daily.py ranks by them.
ROLES = ("owner", "decider", "asked", "affected", "informed")
IMPACTS = ("schedule", "fault", "blocking", "direction", "progress", "chore")
# What discovery made of an active unit. Asked for every one, so that a unit it passed over shows.
VERDICTS = ("known", "new", "request", "none")
# What came of a request so far. A promise is work still to do; the runner drops only what is done.
ANSWERS = ("none", "promised", "done")
JUDGMENT = {"role": {"enum": list(ROLES)}, "impact": {"enum": list(IMPACTS)}, "favored": B}

URLS = _arr(_obj(["ref", "url"], ref=S, url=S))

CHECK = _obj(["providers"], providers=_arr(_obj(["name", "reachable"], name=S, reachable=B, fresh_until=S, ingested_at=S)))

DISCOVER = _obj(
    ["active_units", "new_issues", "covered"],
    active_units=_arr(_obj(["unit", "about", "verdict"], unit=S, title=S, about=S, verdict={"enum": list(VERDICTS)})),
    link_hints=_arr(_obj(["unit", "issue", "via"], unit=S, issue=S, via={"enum": ["anchor", "judgment"]}, reason=S)),
    new_issues=_arr(_obj(["title", "units", "messages", *JUDGMENT], title=S, summary=S, units=_arr(S), messages=_arr(S), anchors=_arr(S), **JUDGMENT)),
    reopen=_arr(_obj(["issue"], issue=S, reason=S)),
    requests=_arr(_obj(["unit", "message_id", "title", "answer", "ts", "impact", "favored"],
                       unit=S, id=S, message_id=S, title=S, answer={"enum": list(ANSWERS)}, ts=S, due=S, impact=JUDGMENT["impact"], favored=B)),
    urls=URLS,
    covered=_arr(S),
)

TRACK = _obj(
    ["facts", "current_state", "covered", "open_items", *JUDGMENT],
    facts=_arr(_obj(["unit", "message_id", "kind", "text", "ts"], unit=S, message_id=S, kind={"enum": list(KINDS)}, text=S, ts=S)),
    **JUDGMENT, current_state=S, blocked=B,
    open_items=_arr(_obj(["who", "what", "done"], id=S, who={"enum": ["user", "other"]}, what=S, due=S, done=B)),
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
