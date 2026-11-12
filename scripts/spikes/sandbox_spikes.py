"""Spikes 1, 2, 8 and 9: boot, egress, tool-input streaming, blob writes on delete.

Creates a throwaway blob container + volume + sandbox from our disk image with the
turn egress policy, runs the checks, then deletes exactly what it created (by id).
Reads names from the `agents` deployment in slot-h-rg1. Throwaway, not product code.

    uv run --directory backend python -I ../scripts/spikes/sandbox_spikes.py <disk-image-id> [--no-model]

--no-model skips the checks that need the group secret model-key (Anthropic calls,
spike 8).
"""

import asyncio
import json
import shlex
import subprocess
import sys
import textwrap
import time
import uuid

from azure.containerapps.sandbox import (
    AzureBlobByoManagedIdentityAuth,
    SandboxGroupIdentitySelector,
    SandboxVolume,
    endpoint_for_region,
)
from azure.containerapps.sandbox.aio import SandboxGroupClient
from azure.identity.aio import DefaultAzureCredential
from azure.storage.blob.aio import BlobServiceClient

from core.infra.sandboxes import build_egress_policy

AGENT = "runuser -u agent --"


def outputs() -> dict[str, str]:
    raw = subprocess.check_output(
        [
            "az",
            "deployment",
            "group",
            "show",
            "-g",
            "slot-h-rg1",
            "-n",
            "agents",
            "--query",
            "properties.outputs",
            "-o",
            "json",
        ]
    )
    out = {k: v["value"] for k, v in json.loads(raw).items()}
    out["subscription"] = subprocess.check_output(
        ["az", "account", "show", "--query", "id", "-o", "tsv"], text=True
    ).strip()
    return out


def log(title: str, body: object = "") -> None:
    print(f"\n=== {title}\n{body}", flush=True)


async def sh(sbx, command: str) -> str:
    result = await sbx.exec(command)
    return f"[exit {result.exit_code}]\n{result.stdout}{result.stderr}"


SPIKE8 = textwrap.dedent(
    """
    import asyncio, json, sys, time
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient
    from claude_agent_sdk.types import StreamEvent

    async def main():
        t0 = time.monotonic()
        deltas = []
        opts = ClaudeAgentOptions(
            cwd="/workspace", model="claude-haiku-5-5", permission_mode="bypassPermissions",
            setting_sources=[], include_partial_messages=True, max_turns=3,
            allowed_tools=["Write"],
        )
        async with ClaudeSDKClient(opts) as c:
            await c.query("Use the Write tool once to create /tmp/big.py: a Python script of "
                          "about 300 lines (a CSV report generator with many small functions). "
                          "No explanation, just the tool call.")
            async for m in c.receive_response():
                if isinstance(m, StreamEvent):
                    e = m.event
                    if e.get("type") == "content_block_start" and e["content_block"]["type"] == "tool_use":
                        deltas.append(("start", time.monotonic() - t0, 0))
                    elif e.get("type") == "content_block_delta" and e["delta"]["type"] == "input_json_delta":
                        deltas.append(("delta", time.monotonic() - t0, len(e["delta"]["partial_json"])))
                    elif e.get("type") == "content_block_stop":
                        deltas.append(("stop", time.monotonic() - t0, 0))
        ds = [d for d in deltas if d[0] == "delta"]
        times = [d[1] for d in ds]
        gaps = [b - a for a, b in zip(times, times[1:])]
        print(json.dumps({
            "events": len(ds), "chars": sum(d[2] for d in ds),
            "first": times[0] if times else None, "last": times[-1] if times else None,
            "max_gap": max(gaps) if gaps else None,
            "biggest_delta": max((d[2] for d in ds), default=0),
            "start": next((d[1] for d in deltas if d[0] == "start"), None),
        }))
        print("DONE")

    asyncio.run(main())
    """
)

TLS_CHECK = textwrap.dedent(
    """
    import ssl, sys, httpx, truststore
    url = sys.argv[1]
    for name, verify in [("truststore", truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)), ("certifi", True)]:
        try:
            r = httpx.get(url, verify=verify, timeout=15, headers={"Authorization": "Bearer x"})
            print(name, r.status_code, r.text[:120])
        except Exception as e:
            print(name, "ERROR", type(e).__name__, str(e)[:160])
    """
)


async def main() -> None:
    disk_image_id = sys.argv[1]
    model = "--no-model" not in sys.argv
    o = outputs()
    api_host = o["apiUrl"].removeprefix("https://").rstrip("/")
    name = f"ws-spike-{uuid.uuid4().hex[:8]}"
    container_id = f"{o['workspaceStorageId']}/blobServices/default/containers/{name}"
    async with (
        DefaultAzureCredential() as cred,
        BlobServiceClient(o["workspaceBlobEndpoint"], cred) as blobs,
        SandboxGroupClient(
            endpoint_for_region(o["sandboxLocation"]),
            cred,
            subscription_id=o["subscription"],
            resource_group=o["sandboxResourceGroup"],
            sandbox_group=o["sandboxGroupName"],
        ) as group,
    ):
        sandbox_id = None
        volume = False
        await blobs.create_container(name)
        log("created container", name)
        try:
            await group.create_volume(
                name,
                type="AzureBlobByo",
                storage_container_resource_id=container_id,
                auth=AzureBlobByoManagedIdentityAuth(
                    identity=SandboxGroupIdentitySelector(
                        kind="UserAssigned", resource_id=o["sandboxIdentityId"]
                    )
                ),
            )
            volume = True
            started = time.monotonic()
            poller = await group.begin_create_sandbox(
                disk=None,
                disk_id=disk_image_id,
                cpu="4000m",
                memory="8192Mi",
                auto_suspend_seconds=7 * 24 * 3600,
                labels={"spike": name},
                environment={"SPIKE_ENV": "from-create"},
                egress_policy=build_egress_policy(api_host),
                volumes=[SandboxVolume(volume_name=name, mountpoint="/workspace")],
                polling_interval=1,
            )
            sbx = await poller.result()
            sandbox_id = sbx.sandbox_id
            log(
                "spike 1: create to Running",
                f"{time.monotonic() - started:.1f}s, id {sandbox_id}",
            )

            log(
                "spike 1: identity and env",
                await sh(
                    sbx,
                    "id; echo HOME=$HOME PATH=$PATH; "
                    "env | sort | grep -E 'ANTHROPIC|CLAUDE|SSL_CERT|NODE_EXTRA|BASH_|SPIKE|RUNNER|DISABLE' ; "
                    "env | grep -ciE 'secret|sandbox-auth' ; which runner python claude; "
                    "ls -ld /workspace /home/agent /home/agent/turns; mount | grep workspace",
                ),
            )
            log(
                "spike 1: agent writes /workspace",
                await sh(
                    sbx,
                    f"{AGENT} sh -c 'touch /workspace/x && mkdir -p /workspace/d && echo ok' ; ls -ln /workspace",
                ),
            )
            log(
                "spike 1: agent login env",
                await sh(sbx, f"{AGENT} env | grep -E 'ANTHROPIC|SSL_CERT|PATH|HOME'"),
            )

            curl = "curl -sS -m 20 -o /dev/null -w '%{http_code}\\n'"
            log(
                "spike 2: example.com (expect denied)",
                await sh(sbx, f"{curl} https://example.com"),
            )
            log(
                "spike 2: API /health (not /internal; expect denied)",
                await sh(sbx, f"{curl} https://{api_host}/health"),
            )
            log(
                "spike 2: API POST /internal (422 = header injected, 401 = not)",
                await sh(
                    sbx,
                    f"curl -sS -m 20 -X POST https://{api_host}/internal/turns/{uuid.uuid4()}/entries "
                    "-H 'Authorization: Bearer x' -H 'content-type: application/json' -d '{}' -w ' %{http_code}\\n'",
                ),
            )
            log(
                "spike 2: API GET /internal (403 = header injected)",
                await sh(
                    sbx,
                    f"curl -sS -m 20 https://{api_host}/internal/sessions/{uuid.uuid4()}/entries "
                    "-H 'Authorization: Bearer x' -w ' %{http_code}\\n'",
                ),
            )
            if model:
                body = json.dumps(
                    {
                        "model": "claude-haiku-5-5",
                        "max_tokens": 5,
                        "messages": [{"role": "user", "content": "Say hi"}],
                    }
                )
                log(
                    "spike 2: Anthropic POST /v1/messages (expect 200)",
                    await sh(
                        sbx,
                        f"curl -sS -m 30 https://api.anthropic.com/v1/messages -H 'x-api-key: placeholder' "
                        f"-H 'anthropic-version: 2023-06-01' -H 'content-type: application/json' "
                        f"-d {shlex.quote(body)} -w ' %{{http_code}}\\n' | tail -c 300",
                    ),
                )
                log(
                    "spike 2: Anthropic GET /v1/models (expect denied)",
                    await sh(
                        sbx,
                        f"{curl} https://api.anthropic.com/v1/models -H 'x-api-key: placeholder' -H 'anthropic-version: 2023-06-01'",
                    ),
                )
            await sbx.write_file("/tmp/tls_check.py", TLS_CHECK)
            log(
                "spike 2: httpx TLS (truststore vs certifi)",
                await sh(
                    sbx,
                    f"{AGENT} /opt/venv/bin/python /tmp/tls_check.py https://{api_host}/internal/sessions/{uuid.uuid4()}/entries",
                ),
            )
            log(
                "spike 2: 8 MB POST to /internal (expect 422/403, not 413)",
                await sh(
                    sbx,
                    'head -c 8000000 /dev/zero | tr \'\\0\' a | sed \'s/^/{"session_id":"x","entries":["/; s/$/"]}/\' > /tmp/big.json; '
                    f"curl -sS -m 60 -X POST https://{api_host}/internal/turns/{uuid.uuid4()}/entries "
                    "-H 'Authorization: Bearer x' -H 'content-type: application/json' --data-binary @/tmp/big.json "
                    "-o /dev/null -w '%{http_code} %{size_upload}\\n'",
                ),
            )

            if model:
                await sbx.write_file("/tmp/spike8.py", SPIKE8)
                for label, env in [
                    ("without flag", ""),
                    (
                        "with CLAUDE_CODE_ENABLE_FINE_GRAINED_TOOL_STREAMING=1",
                        "CLAUDE_CODE_ENABLE_FINE_GRAINED_TOOL_STREAMING=1",
                    ),
                ]:
                    tag = "a" if not env else "b"
                    await sbx.exec(
                        f"chmod 644 /tmp/spike8.py; {AGENT} env {env} setsid nohup /opt/venv/bin/python /tmp/spike8.py > /tmp/s8{tag}.log 2>&1 &"
                    )
                    out = ""
                    for _ in range(60):
                        await asyncio.sleep(5)
                        out = (await sbx.exec(f"cat /tmp/s8{tag}.log")).stdout
                        if "DONE" in out or "Traceback" in out:
                            break
                    log(f"spike 8: tool-input deltas {label}", out[-1500:])

            log(
                "spike 9: write files, then delete the sandbox at once",
                await sh(
                    sbx,
                    f"{AGENT} sh -c 'mkdir -p /workspace/s9 && head -c 5000000 /dev/urandom > /workspace/s9/big.bin "
                    "&& echo hello > /workspace/s9/tmp.txt && mv /workspace/s9/tmp.txt /workspace/s9/final.txt "
                    '&& /opt/venv/bin/python -c "open(\\"/workspace/s9/py.txt\\",\\"w\\").write(\\"x\\"*100000)" && ls -l /workspace/s9\'',
                ),
            )
            decisions = (
                await sbx.get_egress_decisions()
                if hasattr(sbx, "get_egress_decisions")
                else None
            )
            if decisions is not None:
                log("egress decisions", str(decisions)[:6000])
        finally:
            if sandbox_id:
                t = time.monotonic()
                poller = await group.get_sandbox_client(sandbox_id).begin_delete(
                    polling_timeout=300
                )
                await poller.result()
                log("deleted sandbox", f"{sandbox_id} in {time.monotonic() - t:.1f}s")
            await asyncio.sleep(2)
            cont = blobs.get_container_client(name)
            listing = [(b.name, b.size) async for b in cont.list_blobs()]
            log(
                "spike 9: blobs after delete (big.bin 5000000, final.txt 6, py.txt 100000)",
                listing,
            )
            if volume:
                await (
                    await group.begin_delete_volume(name, polling_timeout=300)
                ).result()
                log("deleted volume", name)
            await blobs.delete_container(name)
            log("deleted container", name)


if __name__ == "__main__":
    asyncio.run(main())
