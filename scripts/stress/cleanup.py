"""Delete everything one stress run created, by the exact ids in its manifest.

Runs inside the API image as the API identity, the only Postgres login, as a
one-off execution of the migration job that start_cleanup.py starts. Not run by
hand. Reads:

    STRESS_MANIFEST  the manifest JSON, from run.py
    API_*            the API's settings, as start_cleanup.py passes them

For each workspace: its sandboxes, volume and blob container go (core's
delete_workspace). Then the conversations' transcript blobs, and the rows:
session entries, turns, conversations, workspaces and users. Throwaway.
"""

import asyncio
import json
import os
import uuid

from azure.identity.aio import DefaultAzureCredential
from azure.storage.blob.aio import BlobServiceClient
from sqlalchemy import delete

from core.infra.azure import open_azure_infra
from core.infra.database import DatabaseSessionManager
from core.infra.database.tables import (
    Conversation,
    SessionEntry,
    Turn,
    User,
    Workspace,
)
from core.workspaces import WorkspaceNotFoundError, delete_workspace

from api.settings import Settings


async def main() -> None:
    manifest = json.loads(os.environ["STRESS_MANIFEST"])
    ids = {
        key: [uuid.UUID(i) for i in manifest[key]]
        for key in ("users", "conversations", "workspaces", "turns")
    }
    print(
        f"Run {manifest['run']}: " + ", ".join(f"{len(v)} {k}" for k, v in ids.items())
    )
    settings = Settings()  # pyright: ignore[reportCallIssue]

    async with (
        DatabaseSessionManager.from_url(
            settings.DATABASE_URL, entra_auth=settings.DATABASE_ENTRA_AUTH
        ) as db,
        open_azure_infra(settings.AZURE) as azure,
    ):
        for workspace_id in ids["workspaces"]:
            async with db.session() as session:
                try:
                    await delete_workspace(session, azure, workspace_id=workspace_id)
                    print(f"workspace {workspace_id}: storage deleted")
                except WorkspaceNotFoundError:
                    print(f"workspace {workspace_id}: already deleted")

        account = f"https://{settings.AZURE.STORAGE_ACCOUNT}.blob.core.windows.net"
        async with (
            DefaultAzureCredential() as credential,
            BlobServiceClient(account, credential) as blobs,
        ):
            container = blobs.get_container_client(settings.AZURE.TRANSCRIPTS_CONTAINER)
            if await container.exists():
                for conversation_id in ids["conversations"]:
                    names = [
                        blob.name
                        async for blob in container.list_blobs(
                            name_starts_with=f"{conversation_id}/"
                        )
                    ]
                    for name in names:
                        await container.delete_blob(name)
                    if names:
                        print(f"conversation {conversation_id}: {len(names)} blobs")

        async with db.session() as session:
            for table, column, key in (
                (SessionEntry, SessionEntry.conversation_id, "conversations"),
                (Turn, Turn.id, "turns"),
                (Conversation, Conversation.id, "conversations"),
                (Workspace, Workspace.id, "workspaces"),
                (User, User.id, "users"),
            ):
                result = await session.execute(
                    delete(table).where(column.in_(ids[key]))
                )
                print(f"{table.__tablename__}: {result.rowcount} rows deleted")
            await session.commit()


asyncio.run(main())
