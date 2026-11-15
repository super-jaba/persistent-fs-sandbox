"""End-to-end stress test: N users, each with a real sandbox and real agent turns.

Each user signs up, creates a conversation, uploads a document into its workspace,
asks the agent to turn it into a workbook and follows the turn's live stream (SSE,
reconnecting with Last-Event-ID). With --resume it then asks for a change to that
workbook, which loads the saved session back. Users start spread over --ramp
seconds. Throwaway, not product code.

    uv run --directory backend python -I ../scripts/stress/run.py \\
        --api "$(make -s api-url)" --users 50 --ramp 30 --file <pdf|docx> [--resume]

Writes out/manifest-<run>.json (exact ids of everything created, kept up to date
while it runs, for cleanup.py) and out/results-<run>.json, and prints a summary.
"""

import argparse
import asyncio
import json
import secrets
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parent / "out"
TURN_LIMIT_S = 40 * 60  # above the API's turn timeout (30 min)

FIRST_PROMPT = (
    "Use Python to analyse {path} and create an Excel workbook summary.xlsx in the "
    "workspace root with one row per section of the document: its title and a "
    "one-sentence summary. Keep it short."
)
RESUME_PROMPT = (
    "Add a column 'Words' to summary.xlsx with the approximate word count of each "
    "section. Modify the existing workbook; don't recreate it."
)


@dataclass
class TurnResult:
    """What one turn did, seen from the client. Times are seconds from the send."""

    turn_id: str | None = None
    status: str | None = None
    stop_reason: str | None = None
    running_s: float | None = None
    first_activity_s: float | None = None
    done_s: float | None = None
    batches: int = 0
    events: int = 0
    reconnects: int = 0
    max_silence_s: float = 0.0
    xlsx: bool | None = None
    error: str | None = None


@dataclass
class UserResult:
    """One simulated user: its ids and turns."""

    index: int
    username: str
    started_at: float = 0.0
    user_id: str | None = None
    conversation_id: str | None = None
    workspace_id: str | None = None
    turns: list[TurnResult] = field(default_factory=list)
    error: str | None = None


class Run:
    """Shared state of one stress run: the client, errors by route and the files."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.id = args.run_id
        self.api = args.api.rstrip("/")
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(60, read=None),
            limits=httpx.Limits(max_connections=None, max_keepalive_connections=None),
        )
        self.users: list[UserResult] = []
        self.http_errors: dict[str, int] = {}
        self.started = datetime.now(UTC)
        OUT.mkdir(exist_ok=True)
        self.manifest_path = OUT / f"manifest-{self.id}.json"
        self.results_path = OUT / f"results-{self.id}.json"

    async def call(
        self, method: str, route: str, path: str, token: str | None = None, **kw
    ) -> httpx.Response:
        """Call the API; any non-2xx is counted under ``route`` and raised."""
        headers = kw.pop("headers", {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        response = await self.client.request(
            method, f"{self.api}{path}", headers=headers, **kw
        )
        if response.is_error:
            key = f"{method} {route} {response.status_code}"
            self.http_errors[key] = self.http_errors.get(key, 0) + 1
            raise RuntimeError(f"{key}: {response.text[:300]}")
        return response

    def save_manifest(self) -> None:
        """Write the exact ids created so far, for cleanup.py."""
        manifest = {
            "run": self.id,
            "api": self.api,
            "users": [u.user_id for u in self.users if u.user_id],
            "conversations": [
                u.conversation_id for u in self.users if u.conversation_id
            ],
            "workspaces": [u.workspace_id for u in self.users if u.workspace_id],
            "turns": [t.turn_id for u in self.users for t in u.turns if t.turn_id],
        }
        self.manifest_path.write_text(json.dumps(manifest, indent=2))


async def simulate(run: Run, user: UserResult) -> None:
    """Run one user's whole workflow, recording failures instead of raising."""
    await asyncio.sleep(user.started_at)
    try:
        password = secrets.token_urlsafe(16)
        token = (
            await run.call(
                "POST",
                "/auth/sign-up",
                "/auth/sign-up",
                data={"username": user.username, "password": password},
            )
        ).json()["access_token"]
        user.user_id = (await run.call("GET", "/me", "/me", token)).json()["id"]
        run.save_manifest()
        conversation = (
            await run.call("POST", "/conversations", "/conversations", token)
        ).json()
        user.conversation_id = conversation["id"]
        user.workspace_id = conversation["workspace_id"]
        run.save_manifest()

        path = f"uploads/{run.args.file.name}"
        signed = (
            await run.call(
                "POST",
                "/workspaces/{id}/files/upload-url",
                f"/workspaces/{user.workspace_id}/files/upload-url",
                token,
                json={"path": path},
            )
        ).json()
        upload = await run.client.request(
            signed["method"],
            signed["url"],
            headers=signed["headers"],
            content=run.args.file.read_bytes(),
        )
        if upload.is_error:
            key = f"PUT blob {upload.status_code}"
            run.http_errors[key] = run.http_errors.get(key, 0) + 1
            raise RuntimeError(f"{key}: {upload.text[:300]}")

        prompts = [FIRST_PROMPT.format(path=path)]
        if run.args.resume:
            prompts.append(RESUME_PROMPT)
        for prompt in prompts:
            result = TurnResult()
            user.turns.append(result)
            await run_turn(run, user, token, prompt, result)
            if result.status != "completed":
                break
    except Exception as exc:
        user.error = f"{type(exc).__name__}: {exc}"


async def run_turn(
    run: Run, user: UserResult, token: str, prompt: str, result: TurnResult
) -> None:
    """Send one message and follow its turn to the end."""
    sent = time.monotonic()
    try:
        turn = (
            await run.call(
                "POST",
                "/conversations/{id}/turns",
                f"/conversations/{user.conversation_id}/turns",
                token,
                json={"prompt": prompt},
            )
        ).json()
        result.turn_id = turn["id"]
        run.save_manifest()
        await asyncio.wait_for(follow(run, token, result, sent), TURN_LIMIT_S)
        final = (
            await run.call("GET", "/turns/{id}", f"/turns/{result.turn_id}", token)
        ).json()
        result.status, result.stop_reason = final["status"], final.get("stop_reason")
        files = (
            await run.call(
                "GET",
                "/workspaces/{id}/files",
                f"/workspaces/{user.workspace_id}/files",
                token,
            )
        ).json()
        result.xlsx = any(f["path"] == "summary.xlsx" for f in files)
    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"


async def follow(run: Run, token: str, result: TurnResult, sent: float) -> None:
    """Read the turn's SSE stream until it finishes, reconnecting as the API asks."""
    last_id: str | None = None
    last_batch = time.monotonic()
    while True:
        headers = {"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}
        if last_id:
            headers["Last-Event-ID"] = last_id
        url = f"{run.api}/turns/{result.turn_id}/events"
        async with run.client.stream("GET", url, headers=headers) as response:
            if response.is_error:
                key = f"GET /turns/{{id}}/events {response.status_code}"
                run.http_errors[key] = run.http_errors.get(key, 0) + 1
                await response.aread()
                raise RuntimeError(f"{key}: {response.text[:300]}")
            event_id, data = None, []
            async for line in response.aiter_lines():
                if line.startswith("id:"):
                    event_id = line[3:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif line == "" and data:
                    now = time.monotonic()
                    result.max_silence_s = max(result.max_silence_s, now - last_batch)
                    last_batch = now
                    result.batches += 1
                    if event_id:
                        last_id = event_id
                    for event in json.loads("\n".join(data)).get("events", []):
                        result.events += 1
                        kind = event.get("type")
                        if kind == "turn_status":
                            if (
                                event["status"] == "running"
                                and result.running_s is None
                            ):
                                result.running_s = now - sent
                            if event["status"] in ("completed", "failed"):
                                result.done_s = now - sent
                                return
                        elif kind in ("text_delta", "tool_start") and (
                            result.first_activity_s is None
                        ):
                            result.first_activity_s = now - sent
                    event_id, data = None, []
        result.reconnects += 1
        await asyncio.sleep(1)


def percentiles(values: list[float]) -> str:
    if not values:
        return "-"
    values = sorted(values)
    p95 = values[min(len(values) - 1, round(0.95 * (len(values) - 1)))]
    return (
        f"p50 {statistics.median(values):6.1f}s  p95 {p95:6.1f}s  "
        f"max {values[-1]:6.1f}s  (n={len(values)})"
    )


def summarize(run: Run) -> None:
    turns = [t for u in run.users for t in u.turns]
    for n in range(1, (2 if run.args.resume else 1) + 1):
        nth = [u.turns[n - 1] for u in run.users if len(u.turns) >= n]
        done = [t for t in nth if t.status == "completed"]
        print(
            f"\nTurn {n}: {len(done)}/{len(run.users)} completed, "
            f"{sum(1 for t in done if t.xlsx)} with summary.xlsx"
        )
        rows = {
            "send -> running": [t.running_s for t in nth],
            "send -> first activity": [t.first_activity_s for t in nth],
            "send -> finished": [t.done_s for t in nth],
        }
        for label, values in rows.items():
            print(f"  {label:<22} {percentiles([v for v in values if v])}")
        silences = percentiles([t.max_silence_s for t in nth])
        print(f"  {'longest stream silence':<22} {silences}")
    print(f"\nSSE reconnects: {sum(t.reconnects for t in turns)}")
    failures = [(u.username, u.error) for u in run.users if u.error] + [
        (u.username, f"{t.status}/{t.stop_reason} {t.error or ''}".strip())
        for u in run.users
        for t in u.turns
        if t.status != "completed"
    ]
    if run.http_errors:
        print("HTTP errors:")
        for key, count in sorted(run.http_errors.items()):
            print(f"  {count:4d}  {key}")
    if failures:
        print("Failures:")
        for username, error in failures:
            print(f"  {username}: {error}")
    print(
        f"\nWindow (UTC): {run.started:%Y-%m-%dT%H:%M:%SZ} .. "
        f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}"
    )
    print(f"Manifest: {run.manifest_path}\nResults:  {run.results_path}")


async def main(args: argparse.Namespace) -> None:
    run = Run(args)
    step = args.ramp / max(args.users - 1, 1)
    run.users = [
        UserResult(index=i, username=f"stress-{run.id}-{i}", started_at=i * step)
        for i in range(args.users)
    ]
    print(f"Run {run.id}: {args.users} users over {args.ramp}s against {run.api}")
    try:
        await asyncio.gather(*(simulate(run, user) for user in run.users))
    finally:
        run.save_manifest()
        run.results_path.write_text(
            json.dumps(
                {
                    "run": run.id,
                    "args": {**vars(args), "file": str(args.file)},
                    "started": run.started.isoformat(),
                    "finished": datetime.now(UTC).isoformat(),
                    "http_errors": run.http_errors,
                    "users": [asdict(u) for u in run.users],
                },
                indent=2,
            )
        )
        await run.client.aclose()
    summarize(run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", required=True, help="API base URL (make api-url)")
    parser.add_argument("--users", type=int, default=10)
    parser.add_argument(
        "--ramp", type=float, default=30, help="seconds to start all users"
    )
    parser.add_argument(
        "--file", type=Path, required=True, help="PDF or DOCX to upload"
    )
    parser.add_argument("--resume", action="store_true", help="send a second turn")
    parser.add_argument("--run-id", default=datetime.now(UTC).strftime("%m%d%H%M"))
    args = parser.parse_args()
    if not args.file.is_file():
        sys.exit(f"No such file: {args.file}")
    asyncio.run(main(args))
