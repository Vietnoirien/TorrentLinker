# tr4ker is no longer a Tracker

ADR-0025 made tr4ker a second Tracker beside c411, with an account, a Catalogue crawl, a passkey RSS feed, Upload publishing (ADR-0026) and a Credits estimate (ADR-0027). On 2026-12-10 the Owner said tr4ker is dead and that new features replace it (#275).

c411 is now the only Tracker. tr4ker's account, Catalogue crawl, passkey RSS feed, Credits estimate, Upload target and multi-target Drafts are removed. If tr4ker's Torznab endpoint still answers, it stays an ordinary Indexer, searched and used for Cross-seed like any other (ADR-0024, ADR-0032), so existing Cross-seeds keep working.

On upgrade, nothing breaks: a tr4ker account in settings becomes an ordinary Indexer with the same key, tr4ker Catalogue rows and payout logs are dropped, and a Local Draft that targets both Trackers keeps its c411 target and revision. The Tracker namespace in the store stays; it simply holds c411 alone.

## Considered Options

- **Hide tr4ker in the interface and keep the code**: rejected; dead code paths still cost tests, migrations and agent tools.
- **Remove every trace, including its Indexer**: rejected; its Torznab endpoint may still serve searches and existing Cross-seeds.

## Consequences

This supersedes ADR-0025, ADR-0026 and ADR-0027. Discovery screens, Profile, Upload, Plans, the companion and the agent tools lose their Tracker picker where c411 is the only choice. Members' access is unchanged. The glossary loses Credits and tr4ker's Draft note.
