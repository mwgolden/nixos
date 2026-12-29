"""The daily token renewal's record (playbooks/openbao-renew-tokens.yaml).

The tokens the openbao hosts make (roles/openbao, tokens.yml and
admin-token.yml) are periodic: each lasts 768h from its last renewal, and
only a deploy of that openbao host renewed them. A daily timer on the UI
machine now renews every one it holds with auth/token/renew-self, which
needs nothing but the token itself, and writes what happened to
ui-state/openbao-tokens.json. The UI warns from that file
(ui/server/openbao.py, token_warnings).

openbao_token_status turns the renewal's answers into that record. A
token renewed now expires its TTL from now. A refused one (403, or 400
for a malformed token) has expired or been revoked: only a deploy of its
openbao host makes it again. A token that couldn't be asked (the router
or OpenBao down, OpenBao sealed) keeps the expiry and renewal time it had
in the previous record, so the warning still comes in time.
"""

import datetime

RENEWED, REFUSED, SEALED, UNREACHABLE, ERROR = "renewed", "refused", "sealed", "unreachable", "error"


def _time(value):
    if isinstance(value, datetime.datetime):
        moment = value
    else:
        moment = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.astimezone(datetime.timezone.utc)


def _iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _state(result):
    if result.get("unreachable"):
        return UNREACHABLE, "the router it is reached through didn't answer"
    status = int(result.get("status", -1) or -1)
    if status == 200:
        return RENEWED, None
    if status in (400, 403):
        return REFUSED, "refused: expired or revoked"
    if status == 503:
        return SEALED, "OpenBao is sealed"
    if status == -1:
        return UNREACHABLE, "no answer from OpenBao"
    return ERROR, f"HTTP {status}"


def openbao_token_answers(answers, openbao, network, items=()):
    """What a renew-self loop's registered result (each item {name, file})
    says, without anything else it holds: the answer carries the token
    itself, which must not reach a fact that could be logged. items are
    the tokens asked about: when the router couldn't be reached at all,
    the result may have no per-item results, and each counts as unreached."""
    if isinstance(answers, dict):
        results = answers.get("results")
        if not isinstance(results, list):
            results = [{"item": item, "unreachable": bool(answers.get("unreachable")), "status": -1}
                       for item in items or []]
    else:
        results = answers or []
    out = []
    for r in results:
        item = r.get("item") or {}
        body = r.get("json") if isinstance(r.get("json"), dict) else {}
        auth = body.get("auth") if isinstance(body.get("auth"), dict) else {}
        out.append({"openbao": openbao, "network": network, "name": item.get("name", ""),
                    "file": item.get("file", ""), "status": r.get("status", -1),
                    "ttl": auth.get("lease_duration", 0), "unreachable": bool(r.get("unreachable"))})
    return out


def openbao_token_status(results, previous=None, now=None):
    """The record to write: {checked, tokens: [{openbao, network, name,
    file, state, renewed, expires, error}]}, in the order given.

    results: one per token asked, {openbao, network, name, file, status,
    ttl, unreachable}, where status is the HTTP status (-1 for none) and
    ttl the seconds OpenBao gave it (auth.lease_duration). previous: the
    last record, or None. now: an ISO time; the current time by default."""
    now = _time(now) if now else datetime.datetime.now(datetime.timezone.utc)
    before = {t.get("file"): t for t in ((previous or {}).get("tokens") or []) if isinstance(t, dict)}
    tokens = []
    for result in results or []:
        state, error = _state(result)
        entry = {key: result.get(key, "") for key in ("openbao", "network", "name", "file")}
        if state == RENEWED:
            ttl = int(result.get("ttl") or 0)
            entry.update(state=state, renewed=_iso(now),
                         expires=_iso(now + datetime.timedelta(seconds=ttl)) if ttl > 0 else None, error=None)
        elif state == REFUSED:
            entry.update(state=state, renewed=(before.get(entry["file"]) or {}).get("renewed"),
                         expires=None, error=error)
        else:
            old = before.get(entry["file"]) or {}
            entry.update(state=state, renewed=old.get("renewed"), expires=old.get("expires"), error=error)
        tokens.append(entry)
    return {"checked": _iso(now), "tokens": tokens}


def openbao_token_lines(record):
    """One line per token, for the run's report."""
    lines = []
    for t in (record or {}).get("tokens") or []:
        where = f"{t['openbao']} {t['name']} ({t['file']})"
        if t["state"] == RENEWED:
            lines.append(f"{where}: renewed, expires {t['expires'] or 'never'}")
        else:
            known = f"; last renewed {t['renewed']}, expires {t['expires']}" if t.get("expires") else ""
            lines.append(f"{where}: NOT RENEWED, {t['error']}{known}")
    return lines or ["No tokens to renew: no openbao host has been deployed."]


def openbao_token_failures(record):
    """The tokens that weren't renewed."""
    return [t for t in (record or {}).get("tokens") or [] if t.get("state") != RENEWED]


class FilterModule:
    def filters(self):
        return {"openbao_token_answers": openbao_token_answers,
                "openbao_token_status": openbao_token_status, "openbao_token_lines": openbao_token_lines,
                "openbao_token_failures": openbao_token_failures}
