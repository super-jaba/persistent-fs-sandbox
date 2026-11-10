---
name: alembic-migrations
description: Rules for managing Alembic migrations in this backend — exactly one migration per PR/branch (squash extras), and migrations are never edited by hand (especially ones merged before this branch); changes go through the models and a regenerated migration. Use whenever creating, changing, squashing, rebasing or reviewing Alembic migrations, or when changing ORM tables in core.infra.database.tables.
---

# Managing Alembic migrations

Alembic lives in `backend/` (`alembic.ini`, `alembic/versions/`). Run every command from `backend/` with `uv run alembic ...`. The ORM models in `core.infra.database.tables` are the source of truth. A migration is generated output, not hand-written code.

Shortcuts in the repo-root `Makefile`: `make migration-new message="<description>"` (autogenerate; a description is required), `make migration-down` (downgrade one revision) and `make migration-head` (show the script head or heads).

## Rule 1: one PR or branch, one migration

A branch adds **at most one** migration file. A migration must never capture incomplete state, such as a half-finished schema from midway through the work. If you generated several while iterating, squash them into one before the branch is reviewed or merged (see "Squash or regenerate" below).

Find the migrations this branch adds:

```sh
git diff --name-only --diff-filter=A main...HEAD -- alembic/versions/
git status --short alembic/versions/   # uncommitted ones too
```

## Rule 2: never edit a migration by hand

Don't change a generated migration file, whether that's its operations, `revision` or `down_revision`. The only exceptions are the message and docstring, which are cosmetic. Instead, change the models, roll back if needed, and regenerate, so the migration always matches the code that produced it.

- **Migrations that came from `main` or another merged branch** (not added on this branch) are **off-limits**. Never edit, delete, squash or downgrade past them. Other environments already ran them. If one of them is wrong, fix the models and generate a **new** migration on top of it.
- **This branch's migration:** don't patch it. Roll it back, delete it, update the models and regenerate it.
- If autogenerate can't express the change (data migrations, some enum, type or server-default changes, renames it would detect as drop+add), **stop and ask the user** instead of hand-editing the output.

## Squash or regenerate this branch's migration

Use this both to squash several migrations into one and to update the single migration after model changes. It needs a reachable development database whose URL is configured for Alembic.

1. Find the branch's migrations (commands above). Note the `down_revision` of the **earliest** one. That is the head this branch started from, normally `main`'s head.
2. If the database has the branch migrations applied, roll back to that revision. Never go further down:
   ```sh
   uv run alembic downgrade <base_revision>
   ```
3. Delete the branch's migration files, and only those.
4. Update the models if needed. Make sure new table modules are imported in `core/infra/database/tables/__init__.py`, or autogenerate won't see them.
5. Generate one migration covering the whole change:
   ```sh
   uv run alembic revision --autogenerate -m "<what this branch changes>"
   ```
6. Review the generated file. If it's wrong, go back to step 2 and fix the models; don't fix the file.
7. Apply it and confirm the models and the database match:
   ```sh
   uv run alembic upgrade head
   uv run alembic check          # must report no new upgrade operations
   uv run alembic heads          # must print exactly one head
   ```

## When `main` gets a new migration while the branch is open

Two heads, or a `down_revision` pointing at a stale revision, means the branch migration has to be regenerated. Don't rewrite `down_revision` and don't create a merge revision. Roll back this branch's migration while still on the old base, delete it, rebase or merge `main`, upgrade to the new head, then regenerate (steps 4–7 above).
