"""Read-only inventory and file evidence for the Sonarr/Radarr migration screen."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

from torrentlinker.paths import PathMapper
from torrentlinker.ranger import same_media

BUCKETS = ("imported", "skipped", "conflicted", "unsupported")


def rows(source, resource, **params):
    result = source.request("GET", resource, **params)
    if not isinstance(result, list) or not all(isinstance(row, dict) for row in result):
        raise ValueError(f"Invalid {resource} inventory.")
    return sorted(result, key=lambda row: row["id"])


def pages(source, resource):
    collected = {}
    page = 1
    while True:
        result = source.request("GET", resource, page=page, pageSize=250)
        records = result["records"]
        before = len(collected)
        collected.update((row["id"], row) for row in records)
        if len(collected) >= result["totalRecords"]:
            return [collected[key] for key in sorted(collected)]
        if len(collected) == before:
            raise ValueError(f"The {resource} inventory changed during the preview. Retry.")
        page += 1


def rooted(remote, roots):
    path = PurePosixPath(remote or "")
    if not path.is_absolute() or ".." in path.parts:
        return None
    return next((root for root in roots if path.is_relative_to(root)), None)


def source_mapping(remote, candidates):
    """Translations may remove a container prefix, retaining whole path components."""
    ranked = defaultdict(set)
    for candidate in candidates:
        candidate = Path(candidate)
        parts = remote.parts[1:]
        for count in range(len(parts), 0, -1):
            suffix = parts[-count:]
            # A configured directory can itself be the root or contain the suffix.
            proposal = (
                candidate if candidate.parts[-count:] == suffix else candidate.joinpath(*suffix)
            )
            if proposal.is_dir():
                ranked[count].add(proposal.resolve())
                break
    if not ranked:
        return None
    best = ranked[max(ranked)]
    return best.pop() if len(best) == 1 else None


def registrations(setup, wanted):
    found = defaultdict(list)
    if not wanted:
        return found
    for profile in setup.settings.client_profiles:
        scope = setup.for_client(profile.id)
        client = scope.client()
        mapper = PathMapper(scope.settings.path_mappings)
        for torrent in client.torrents(with_files=False):
            hash_ = torrent.hash.casefold()
            if hash_ in wanted:
                found[hash_].append((profile.id, torrent, mapper, client.files(torrent.hash)))
    return found


def local_file(setup, path, size):
    try:
        path = setup.path_under_root(str(path), directory=False)
        return path if path.is_file() and path.stat().st_size == size else None
    except (OSError, RuntimeError, ValueError):
        return None


def proof(setup, item, root, local, events, found):
    source = PurePosixPath(item["path"])
    size = item["size"]
    original = local_file(setup, local.joinpath(*source.relative_to(root).parts), size)
    if not original or not original.is_relative_to(local):
        return None, "file_missing_or_size_differs"
    matches = set()
    for event in events:
        data = event.get("data") or {}
        if str(event.get("eventType", "")).lower() != "downloadfolderimported":
            continue
        if data.get("importedPath") and data["importedPath"] != str(source):
            continue
        if event.get("downloadId"):
            matches.add(event["downloadId"].casefold())
    if not matches:
        return None, "no_import_history"
    if len(matches) != 1:
        return None, "ambiguous_import_history"
    hash_ = matches.pop()
    clients = found.get(hash_, [])
    if len(clients) != 1:
        return None, "ambiguous_torrent" if clients else "torrent_missing"
    profile, torrent, mapper, files = clients[0]
    choices = []
    for name, length in files.items():
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or length != size:
            continue
        raw = str(torrent.save_path.joinpath(*relative.parts))
        path = local_file(setup, mapper.to_local(raw), size)
        if not path:
            continue
        if path == original:
            relation = "docker_path_alias"
        elif path.samefile(original):
            relation = "hardlink"
        elif same_media(path, original):
            relation = "independent_copy"
        else:
            continue
        choices.append(
            dict(
                source_path=str(source),
                local_path=str(original),
                size=size,
                download_id=hash_,
                client_id=profile,
                client_path=raw,
                torrent_local_path=str(path),
                relationship=relation,
            )
        )
    if len(choices) == 1:
        return choices[0], "verified"
    return None, "ambiguous_torrent_file" if choices else "torrent_file_differs"


def preview(setup, source, app):
    status = source.status(app)
    if app != "radarr":
        raise ValueError("This preview currently requires Radarr.")
    roots = sorted(
        (PurePosixPath(r["path"]) for r in rows(source, "rootfolder")),
        key=lambda r: (-len(r.parts), str(r)),
    )
    candidates = [*setup.roots, *(folder.path for folder in setup.settings.library_folders)]
    mappings = {r: source_mapping(r, candidates) for r in roots}
    titles = rows(source, "movie")
    inventory = {
        key: rows(source, key) for key in ("downloadclient", "qualityprofile", "exclusions")
    }
    queue = pages(source, "queue")
    history = pages(source, "history")
    events = defaultdict(list)
    for row in history:
        events[row.get("movieId")].append(row)
    found = registrations(
        setup,
        {
            str(row["downloadId"]).casefold()
            for row in history
            if row.get("downloadId") and row.get("eventType") == "downloadFolderImported"
        },
    )
    records = {bucket: [] for bucket in BUCKETS}

    def add(bucket, kind, row, reason, **details):
        records[bucket].append(
            dict(
                kind=kind,
                id=row["id"],
                title=row.get("title") or row.get("name") or "",
                reason=reason,
                **details,
            )
        )

    files = []
    for title in titles:
        for row in rows(source, "moviefile", movieId=title["id"]):
            path = row.get("path") or str(PurePosixPath(title["path"]) / row["relativePath"])
            files.append((title, {**row, "path": path}))
    root_proofs = {}
    attempted = {}
    repeated_paths = Counter(row["path"] for _, row in files)
    for title, row in files:
        root = rooted(row["path"], roots)
        if (
            root is None
            or not mappings[root]
            or root in root_proofs
            or repeated_paths[row["path"]] > 1
        ):
            continue
        evidence, reason = proof(setup, row, root, mappings[root], events[title["id"]], found)
        attempted[row["id"]] = reason
        if evidence:
            root_proofs[root] = evidence
    summary = [
        {
            "source": str(r),
            "local": str(mappings[r]) if mappings[r] else None,
            "proof": root_proofs.get(r),
        }
        for r in roots
    ]
    excluded = {r.get("tmdbId") for r in inventory["exclusions"]}
    identities = Counter(t.get("tmdbId") for t in titles)
    by_title = defaultdict(list)
    for title, row in files:
        root = rooted(row["path"], roots)
        local = None
        if root is None or not mappings[root]:
            bucket, reason = "skipped", "unmapped_root"
        elif repeated_paths[row["path"]] > 1:
            bucket, reason = "conflicted", "duplicate_destination"
        elif root not in root_proofs:
            reason = attempted.get(row["id"], "unproven_root")
            bucket = "conflicted" if reason.startswith("ambiguous_") else "skipped"
        elif title.get("tmdbId") in excluded:
            bucket, reason = "skipped", "excluded"
        else:
            local = local_file(
                setup, mappings[root] / PurePosixPath(row["path"]).relative_to(root), row["size"]
            )
            if local and local.is_relative_to(mappings[root]):
                bucket, reason = "imported", "verified_path"
            else:
                local = None
                bucket, reason = "conflicted", "file_missing_or_size_differs"
        add(bucket, "moviefile", row, reason, local_path=str(local) if local else None)
        by_title[title["id"]].append((bucket, reason))
    for title in titles:
        identity = title.get("tmdbId")
        if not identity or identities[identity] > 1:
            bucket, reason = "conflicted", "missing_or_duplicate_tmdb_id"
        elif identity in excluded:
            bucket, reason = "skipped", "excluded"
        else:
            bucket, reason = next(iter(by_title[title["id"]]), ("skipped", "no_file"))
        add(bucket, "movie", title, reason, tmdb_id=identity)
    for kind, entries in {**inventory, "queue": queue}.items():
        for row in entries:
            unsupported = str(row.get("protocol", "")).lower() == "usenet"
            add(
                "unsupported" if unsupported else "imported",
                kind,
                row,
                "usenet" if unsupported else "read",
            )
    return {
        "source": status,
        "roots": summary,
        "counts": {k: len(v) for k, v in records.items()},
        "records": records,
    }
