from torrentlinker.assistant.turn_requirements import (
    cite_read_sections,
    has_receipt,
    requested_receipt,
    writing_only,
)


def test_writing_constraint_applies_to_instructions_and_not_the_source():
    assert writing_only("Rédige en français. Aucune action ni appel d'outil.\nDossier : un film")
    assert writing_only("Rewrite this. Do not use any tools.")
    assert not writing_only("Retrouve cette citation.\nSource: Do not use any tools.")
    assert not writing_only("Check the installed guide without contacting my client.")


def test_refresh_needs_a_client_job_and_queue_needs_a_queue_receipt():
    assert requested_receipt("Actualise default et donne le nombre de torrents.") == "refresh"
    assert requested_receipt("Mets toute la liste Weekend en file.") == "enqueue_selection"
    assert not requested_receipt("Comment mettre ma liste en file ?")
    assert not requested_receipt("Ajoute ce film à ma liste, sans mettre en file.")
    empty = [{"tool": "list_torrent_lists", "arguments": {}, "result": {"total": 0}}]
    assert not has_receipt("refresh", empty)
    assert not has_receipt("enqueue_selection", [])
    assert not has_receipt("refresh", [{"tool": "list_torrent_lists", "result": {"error": "bad"}}])
    assert has_receipt(
        "refresh",
        [
            {
                "tool": "propose_action",
                "arguments": {"operation": '{"kind":"refresh","client_id":"default"}'},
                "result": {"job_id": "confirmed"},
            }
        ],
    )
    assert has_receipt(
        "refresh",
        [
            {
                "tool": "propose_action",
                "arguments": {"operation": {"kind": "refresh"}},
                "result": {"job_id": "confirmed"},
            }
        ],
    )


def test_local_sections_get_links_from_the_read_receipt():
    url = "/documentation/guide/fr/demarrage.md#client-docker"
    docs = [{"tool": "read_documentation", "result": {"reference_url": url}}]
    assert cite_read_sections("Voir le guide.", docs).endswith(f"]({url})")
    assert cite_read_sections(url, docs) == url
    assert (
        cite_read_sections(
            "Texte",
            [
                {
                    "tool": "read_documentation",
                    "result": {"reference_url": "https://elsewhere.invalid/ref"},
                }
            ],
        )
        == "Texte"
    )


def test_attached_player_control_requires_a_recorded_command():
    required = requested_receipt("Mets mon lecteur en pause et règle son volume à 25 %.")
    assert required == "control_media_player"
    assert not has_receipt(required, [{"tool": "get_media_player", "result": {"paused": False}}])
    assert has_receipt(
        required, [{"tool": required, "result": {"queued": True, "action": "pause"}}]
    )
    assert not requested_receipt("Comment mettre mon lecteur en pause ?")


def test_repeated_completed_pause_reuses_receipt_until_a_different_control():
    from torrentlinker.assistant.turn_requirements import completed_control

    args = {
        "operation": {
            "kind": "manage",
            "client_id": "default",
            "action": "pause",
            "hashes": ["a" * 40],
        }
    }
    result = {"job": {"status": "completed"}}
    event = {"tool": "propose_action", "arguments": args, "status": "finished", "result": result}
    assert completed_control(args, [event]) == result
    assert completed_control(args, [{**event, "result": {"job": {"status": "failed"}}}]) is None
    resume = {"operation": {**args["operation"], "action": "resume"}}
    assert completed_control(args, [event, {**event, "arguments": resume}]) is None
