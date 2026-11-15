"""Start cleanup.py in Azure for one stress manifest and wait for it to finish.

The developer has no Postgres login, so cleanup.py runs as a one-off execution of
the migration job (the API image and identity), with the API's settings and the
job's direct database URL. Started through ARM, not `az containerapp job start`,
whose argument parsing can't pass `python -c <code>`. Throwaway.

    python3 scripts/stress/start_cleanup.py scripts/stress/out/manifest-<run>.json \\
        [--rg slot-h-rg2] [--app ca-agents-api-h-cus] [--job job-agents-migrate-h-cus]
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
API_VERSION = "2024-03-01"
# Replaced: the job's direct URL instead of PgBouncer, unused secrets, no loop.
OVERRIDDEN = {"API_DATABASE_URL", "API_DATABASE_PGBOUNCER", "API_TURN_RECOVERY"}


def az(*args: str) -> str:
    return subprocess.check_output(["az", *args, "-o", "json"], text=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--rg", default="slot-h-rg2")
    parser.add_argument("--app", default="ca-agents-api-h-cus")
    parser.add_argument("--job", default="job-agents-migrate-h-cus")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    print(
        f"Run {manifest['run']}: "
        + ", ".join(
            f"{len(manifest[k])} {k}"
            for k in ("users", "conversations", "workspaces", "turns")
        )
    )

    job = json.loads(az("containerapp", "job", "show", "-n", args.job, "-g", args.rg))
    container = job["properties"]["template"]["containers"][0]
    job_env = {e["name"]: e.get("value") for e in container["env"]}
    app = json.loads(az("containerapp", "show", "-n", args.app, "-g", args.rg))
    env = [
        e
        for e in app["properties"]["template"]["containers"][0]["env"]
        if "value" in e and e["name"] not in OVERRIDDEN
    ]
    env += [
        {"name": "API_DATABASE_URL", "value": job_env["DATABASE_URL"]},
        {"name": "API_TURN_RECOVERY", "value": "false"},
        {"name": "API_JWT_SECRET", "value": "unused"},
        {"name": "API_SANDBOX_AUTH_SECRET", "value": "unused"},
        {"name": "STRESS_MANIFEST", "value": json.dumps(manifest)},
    ]
    body = {
        "containers": [
            {
                "name": container["name"],
                "image": container["image"],
                "command": ["python", "-c", (HERE / "cleanup.py").read_text()],
                "env": env,
                "resources": {"cpu": 0.5, "memory": "1Gi"},
            }
        ]
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
        json.dump(body, f)
        f.flush()
        started = json.loads(
            az(
                "rest",
                "--method",
                "post",
                "--url",
                f"https://management.azure.com{job['id']}/start?api-version={API_VERSION}",
                "--body",
                f"@{f.name}",
            )
        )
    execution = started["name"]
    print(f"Started {execution}")
    while True:
        status = json.loads(
            az(
                "containerapp",
                "job",
                "execution",
                "show",
                "-n",
                args.job,
                "-g",
                args.rg,
                "--job-execution-name",
                execution,
                "--query",
                "properties.status",
            )
        )
        if status not in ("Running", "Processing", None):
            break
        time.sleep(5)
    print(f"Cleanup {execution} ended as {status}. Its output:")
    print(
        f"  az containerapp job logs show -n {args.job} -g {args.rg} "
        f"--execution {execution} --container {container['name']}"
    )
    sys.exit(0 if status == "Succeeded" else 1)


if __name__ == "__main__":
    main()
