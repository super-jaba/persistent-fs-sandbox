# sandbox

The turn runner, baked into the sandbox image. One sandbox runs one turn: the API writes `turn.json` (`agent_protocol.TurnSpec`) to the sandbox's local disk and starts `runner <turn.json>`. The runner:

1. resumes the conversation's Claude session from the API (`GET /internal/sessions/{id}/entries`), unless it is the first turn;
2. runs the Claude Agent SDK on the prompt in `/workspace` (the workspace's blob container), under `timeout_s`;
3. ships the CLI's transcript to the API at save points and waits for each ack;
4. reports the result (`POST /internal/turns/{id}/complete`) and exits.

It never imports `core` and holds no secrets. The egress proxy adds the Anthropic key and `X-Sandbox-Auth`; the runner sends only the turn's bearer token.

## Modules

| Module | Role |
| --- | --- |
| `main.py` | Entry point (`runner`): reads settings and spec, runs the turn, sets the exit code |
| `settings.py` | `Settings`: `RUNNER_`-prefixed env vars (pydantic-settings) |
| `turn.py` | Orchestration: check-in, SDK options, heartbeats, message loop, timeout, final flush, result |
| `events.py` | `LiveEvents`: stream events mapped to live events, sent in the background |
| `client.py` | `ApiClient`, the httpx client for the API's `/internal` routes: response policy, retries, check-in, heartbeat |
| `store.py` | `LoadOnlyStore`: SDK `SessionStore` that only loads (resume); `append()` is a no-op |
| `shipper.py` | `TranscriptShipper`: sends unacknowledged transcript lines, in batches of up to 8 MiB |
| `hooks.py` | Save-point hooks and the background-Bash guard |
| `state.py` | `TurnState`: the turn's first failure, shared by the hooks and the loop |
| `prompt.py` | Text appended to Claude Code's system prompt |

## Save points

The CLI writes its transcript asynchronously, about 0.1 s behind the hooks, and writes a tool's result only after `PostToolUse` returns. So:

- `PreToolUse` on `Bash|Write|Edit|NotebookEdit` waits (up to 5 s) until the assistant message with the call is in the file, then ships everything up to it. A decision is saved before it runs, and so is every earlier tool result.
- `PostToolUse`, `PostToolUseFailure` and `Stop` ship what is there without waiting. That is the step before.
- After the result message, a final flush waits for the last assistant message, then the runner reports.

If a save fails, the hook denies the tool and returns `continue: false`; the CLI ends the turn and the runner reports `failed (log_unavailable)`. A 409 means the turn is no longer running: the runner stops without reporting.

## Live events

With partial messages on, the SDK yields stream events among the messages.
`LiveEvents` (`events.py`) maps them to `agent_protocol` events: `text_delta`,
`tool_start`, `tool_input_delta` (the tool's input as the model writes it; the
CLI's fine-grained tool streaming is forced on, or a long input can arrive in one
piece) and `tool_result` (at most 4,000 characters). A sender task posts them
every 150 ms; a failed POST is retried later, a backlog over 5 MB becomes a `gap`,
and a 409 or other 4xx stops the sending. It never blocks or fails the turn. At
the end the runner sends what is left (up to 3 s) before reporting the result, so
the UI gets the last deltas before the API ends the stream. The runner never
sends `turn_status`; the API does.

## Check-in

Before anything else, the runner sends `POST /internal/turns/{turn_id}/start` and
waits for the answer, retrying like a save. Only that makes the turn `running`; a
turn stopped before then is already `failed`, so the API answers 409 and the runner
exits (code 2) without starting the agent. That way a turn the API has finished
never has an agent changing the workspace. If the check-in can't get through, the
runner exits (code 3) and the API fails the turn a minute after launch.

## Heartbeats

From the check-in, before the agent starts (loading the history can take up to a
minute), until
the result is reported, a task sends `POST /internal/turns/{turn_id}/heartbeat`
every `RUNNER_HEARTBEAT_INTERVAL_S` (15 s): one attempt each, a failure is only
logged. The API's recovery loop probes a runner it hasn't heard from in 60 s, and
fails the turn as `lost` if the runner is gone, or alive but silent for 5 min
(e.g. a blocked event loop). A 409 means the turn is being stopped: it is handled
like a 409 on a save, so the agent is interrupted and nothing is reported. The
heartbeat says the runner is alive, not that the agent makes progress; a stalled
CLI still runs until the turn's timeout.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Completed and reported |
| 1 | Failed (`log_unavailable`, `history_unavailable`, `timeout` or `error`) and reported |
| 2 | Superseded: the API answered 409; nothing reported |
| 3 | Couldn't report the result (or check in, or read `turn.json`) |

## Settings

`RUNNER_`-prefixed env vars (`sandbox.settings.Settings`); the turn itself comes from `turn.json`. Empty variables count as unset.

| Variable | Default | Meaning |
| --- | --- | --- |
| `RUNNER_WORKSPACE_DIR` | `/workspace` | The agent's working directory. Must be the same for every turn of a conversation (the transcript's project key comes from it) |
| `RUNNER_SAVE_RETRY_S` | `30` | How long a failing API call is retried (5xx, 429, timeouts, network) |
| `RUNNER_REQUEST_TIMEOUT_S` | `30` | Timeout of each HTTP request |
| `RUNNER_HEARTBEAT_INTERVAL_S` | `15` | How often the runner tells the API it is alive |
| `RUNNER_HOOK_TIMEOUT_S` | `90` | The CLI's timeout per hook. Must exceed the two above combined: a hook that times out is skipped, and the save point with it |
| `RUNNER_LOG_LEVEL` | `INFO` | Log level (logs go to stderr) |
| `RUNNER_SANDBOX_AUTH` | unset | `X-Sandbox-Auth` to send yourself, only outside a sandbox (against the real API, set it to `API_SANDBOX_AUTH_SECRET`). In a sandbox the egress proxy adds the header |

The image sets the CLI environment (`ANTHROPIC_API_KEY=placeholder`, telemetry and auto-update off, `BASH_MAX_TIMEOUT_MS=600000`, the system CA bundle for Python and the CLI); see the `Dockerfile`.

## Tools

`Task`/`Agent` (subagent transcripts aren't shipped), `WebSearch` (runs on Anthropic's side, bypassing egress) and `WebFetch` are disallowed. Background Bash is denied. Thinking is off: live events don't carry it, so the UI would show nothing while the model thinks. MCP servers are off, including a logged-in account's claude.ai connectors. Everything the agent's scripts use is in the image (pandas, openpyxl, python-docx, pdfplumber, pymupdf, poppler-utils); there is no pip at runtime. LibreOffice isn't installed, so DOCX can't be rendered to PDF or images.

## Memory

A command that runs out of memory fails alone: the agent sees it killed and carries on, and the CLI and the runner keep running.

- **The cgroup tree.** The launcher's `exec` runs as root, and `agent-cgroup` (`bin/`) builds the tree before starting the runner as `agent`:
  - every process already running moves to `<container>/system`;
  - the runner and the CLI go in `<container>/agent/main`;
  - `agent/` gets all the memory except 128 MiB.
- **Bash commands.** The runner sets `CLAUDE_CODE_TOOL_MEMORY_LIMIT` from `RUNNER_TOOL_MEMORY_LIMIT_MB` (6 GiB by default). The CLI then creates `agent/claude-code-bash` with that limit and runs every Bash command in it, background and `setsid` children included. The commands share the limit.
- **What the agent can't change.** `agent/` and its `cgroup.procs` belong to `agent`, so the CLI can create the tool cgroup and move shells into it. The limits stay root's, and nothing can move into `system/`.
- **Images.** The Read tool decodes images inside the CLI, so a `PreToolUse` hook refuses images over `RUNNER_READ_IMAGE_MAX_MEGAPIXELS` (50 by default), going by their header.
- **Without a writable cgroup2** (locally, for one), commands run uncapped.

## Running locally

From the repo root, with a `turn.json` (`agent_protocol.TurnSpec`) whose `api_base_url` and `token` point at a running API:

```sh
make sandbox-run spec=/tmp/turn.json workspace=/tmp/ws
```

Outside a sandbox, set `RUNNER_SANDBOX_AUTH` to the API's `API_SANDBOX_AUTH_SECRET`.

Set `ANTHROPIC_API_KEY` for local runs: `sandbox-run` then gives the CLI its own config dir, as in the sandbox. Without a key, the CLI falls back to your Claude login, and your account's context (your email address, for one) ends up in the transcript.

Image: `make sandbox-image` builds `agents-sandbox:dev` for the local platform; add `platform=linux/amd64` for ACA Sandboxes.
