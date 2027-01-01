# BACCARAT INTELLIGENCE — isolated prototype

This research code is kept in a **feature branch** of the legacy 21_TK repository, not in the live baccarat bot. No Telegram sending, no betting, no real-bank management, no external AI/API requests and no automatic deployment. Python standard library only.

## Run

From repository root:

```bash
python -m unittest discover -s intelligence/tests -v
python -m intelligence.cli path/to/finalized_games.jsonl --db intelligence_data/lab.sqlite3
```

Expected JSONL fields: `seq` (absolute sequence), `game_day`, `number` (1..1440), `source_id`, `settled_at` (Unix seconds), `player` and `banker` (rank+suit concatenated, e.g. `6♠K♣`). Only **complete, source-confirmed finished games** can be imported. Do not feed screenshots/odds examples into this input. The supplied Baccarat_751.json is a separate **read-only parser fixture** with 113 observations, not live prices or games.

## Current limitations

Prototype contains deterministic SIX PLAYER, SIX DEALER, ROYAL +5 trigger reconstruction, anomaly exclusions, exact-offset settlement and basic D0 counters. It is not the full strategy selection system from BACCARAT INTELLIGENCE brief. No market-ID verification, virtual accounting with real odds, random-control cross-validation, historic backfill or protected UI yet. Corrections and late rows are quarantined for review, not silently rewritten. No claims of predictive edge are made. The trigger definitions were read from foot_live source, but this branch does not copy active bot code or secrets.

## Isolation and rollback

Current feature branch: `feature/baccarat-intelligence-lab`. Legacy original backup: `backup/legacy-21tk-20270101` at commit `c94ac453b5c08ac4c0395dba33b0eb99ec155177`. Main is untouched. Remove the feature branch to discard the prototype. Never point existing BotHost deployment at this branch without separate approval and a safe data migration.

No local runtime or BotHost integration is activated automatically.
