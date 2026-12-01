"""Honour explicit instructions for this turn and verify claims against its tool receipts."""

import json
import re
from urllib.parse import urlsplit


def writing_only(request: str) -> bool:
    # Instructions precede the supplied source material. Text quoted inside a dossier
    # or a code block does not select the mode for the conversation.
    instruction = re.split(
        r"(?:^|\n)(?:dossier|source|excerpt)\s*:|\x60\x60\x60", request, maxsplit=1, flags=re.I
    )[0]
    return bool(
        re.search(
            r"\b(?:no tools?\b|(?:do not|don't|never) (?:call|use) (?:any )?tools?\b|"
            r"sans (?:aucun )?(?:appel d['’])?outils?\b|"
            r"aucun(?:e action ni)? (?:appel d['’])?outils?\b)",
            instruction,
            re.I,
        )
    )


def requested_receipt(request: str) -> str:
    """Only direct requests. Never turn discussion, negation or quoted examples into actions."""
    action = request.strip().casefold()
    if (
        re.match(r"(?:mets|mettez|pause|set|put|règle|réglez)\b", action)
        and re.search(r"\b(?:lecteur|player)\b", action)
        and re.search(r"\b(?:pause|volume)\b", action)
    ):
        return "control_media_player"
    if re.match(r"(?:actualise[rz]?|rafraîchi[rs]|refresh)\b", action) and re.search(
        r"\btorrents?\b", action
    ):
        return "refresh"
    first_clause = re.split(r"[.;!?\n]|,|\b(?:sans|without|ne|do not|don't)\b", action, maxsplit=1)[
        0
    ]
    if re.match(r"(?:mets|mettez|ajoute[rz]?|enqueue|queue|add|put)\b", first_clause):
        if re.search(r"\b(?:liste?|list)\b", first_clause) and re.search(
            r"\b(?:en file|à la file|(?:to|in|into) (?:my |the )?queue|enqueue|queue)\b",
            first_clause,
        ):
            return "enqueue_selection"
    return ""


def has_receipt(required, events):
    for event in events:
        result = event.get("result") or {}
        if required == "refresh":
            if event["tool"] != "propose_action":
                continue
            operation = event["arguments"].get("operation")
            if isinstance(operation, str):
                try:
                    operation = json.loads(operation)
                except ValueError:
                    continue
            if not isinstance(operation, dict) or operation.get("kind") != "refresh":
                continue
        elif event["tool"] != required:
            continue
        if required == "control_media_player" and result.get("queued"):
            return True
        if result.get("job_id") or result.get("requires_owner_approval") or result.get("error"):
            return True
    return False


def cite_read_sections(text, events):
    urls = []
    for event in events:
        if event["tool"] != "read_documentation":
            continue
        result = event.get("result") or {}
        url = result.get("reference_url") or ""
        link = urlsplit(url)
        if (
            re.fullmatch(r"/documentation/guide/[a-z]{2}/[\w./-]+\.md", link.path)
            and not (link.scheme or link.netloc or link.query or ".." in link.path.split("/"))
            and re.fullmatch(r"[\w-]*", link.fragment)
            and url not in urls
            and url not in text
        ):
            urls.append(url)
    return text + "".join(f"\n\n[{url.split('/')[-1].split('.md')[0]}]({url})" for url in urls)
