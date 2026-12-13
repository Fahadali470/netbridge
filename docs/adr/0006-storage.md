# ADR 0006: Local storage and migrations

Status: accepted (implemented on desktop).

Decision: SQLite per device, schema versioned with `PRAGMA user_version`, append-only list of migrations, each applied
in one transaction. A database newer than the app is refused. Android uses Room with an equivalent schema.

Why: embedded, no server, transactional, supported everywhere. Migrations in code keep upgrades testable.

Alternatives considered:
- JSON files: used briefly for trust data (Phase 4); no transactions, no queries, hard to evolve; replaced and imported once.
- An ORM or Alembic: extra dependency for a small schema.

Consequences: the database is not encrypted (it holds peer certificates, names, history; no private keys). Documented in
DATABASE_SCHEMA.md and SECURITY.md.
