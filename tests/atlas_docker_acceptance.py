"""Run the real Atlas acceptance test in a disposable local Docker deployment.

Usage: python tests/atlas_docker_acceptance.py --image complyr-atlas-complete-validation:local
Optional --keep leaves this script's labeled containers for inspection. Without
it, cleanup removes only this run's labeled containers/anonymous test volumes.
Existing Compose containers, databases, volumes and local source files are untouched.
"""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
LABEL = "complyr.atlas.acceptance"


def docker(*args, env=None, check=True):
    return subprocess.run(["docker", *args], env=env, check=check, capture_output=True, text=True, timeout=60)


def wait_until(probe, description, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if probe():
                return
        except (httpx.HTTPError, subprocess.CalledProcessError):
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {description}")


def diagnose_startup(api_name):
    """Expose startup exceptions hidden by logging setup, without printing secrets."""
    state = json.loads(docker("inspect", api_name).stdout)[0]
    env = dict(os.environ)
    env.update(dict(item.split("=", 1) for item in state["Config"]["Env"] if "=" in item))
    networks = list(state["NetworkSettings"]["Networks"])
    command = """import asyncio
from app.main import app, lifespan
async def run():
    async with lifespan(app):
        print('LIFESPAN_OK')
asyncio.run(run())
"""
    variables = ("DATABASE_URL", "REDIS_URL", "PRAG_REDACTION_SECRET", "AUTO_PIPELINE_ENABLED",
                 "NVIDIA_API_KEY", "TYPESAFE_API_KEY", "COMPLYR_ENV", "ORCHESTRATION_BACKEND")
    flags = tuple(arg for variable in variables for arg in ("-e", variable))
    result = docker("run", "--rm", "--network", networks[0], *flags, state["Config"]["Image"],
                    "python", "-c", command, env=env, check=False)
    diagnostic = result.stdout + result.stderr
    for variable in ("DATABASE_URL", "REDIS_URL", "PRAG_REDACTION_SECRET"):
        diagnostic = diagnostic.replace(env[variable], "[REDACTED]")
    print(diagnostic, flush=True)


def cleanup_run(run_id):
    """Delete only resources whose labels and names prove ownership by this run."""
    if not re.fullmatch(r"[a-f0-9]{12}", run_id):
        raise ValueError("Invalid validation run identifier")
    prefix = f"complyr-atlas-{run_id}-"
    for container_id in docker("ps", "-aq", "--filter", f"label={LABEL}={run_id}").stdout.split():
        state = json.loads(docker("inspect", container_id).stdout)[0]
        if (state["Config"].get("Labels") or {}).get(LABEL) != run_id or not state["Name"].lstrip("/").startswith(prefix):
            raise RuntimeError("Refusing to remove a container not owned by this validation run")
        docker("rm", "--force", "--volumes", container_id)
    for network_id in docker("network", "ls", "-q", "--filter", f"label={LABEL}={run_id}").stdout.split():
        state = json.loads(docker("network", "inspect", network_id).stdout)[0]
        if (state.get("Labels") or {}).get(LABEL) != run_id or not state["Name"].startswith(prefix):
            raise RuntimeError("Refusing to remove a network not owned by this validation run")
        docker("network", "rm", network_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="complyr-atlas-complete-validation:local")
    parser.add_argument("--port", type=int, default=18082)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Use an unprivileged local port")
    run_id = uuid.uuid4().hex[:12]
    prefix = f"complyr-atlas-{run_id}"
    network, pg, redis, api, worker = (prefix + suffix for suffix in ("-net", "-pg", "-redis", "-api", "-worker"))
    containers = []
    network_created = False
    env = dict(os.environ)
    env.update(POSTGRES_USER="complyr_test", POSTGRES_DB="complyr_test_atlas_acceptance",
               POSTGRES_PASSWORD=secrets.token_urlsafe(32), VALIDATION_REDIS_PASSWORD=secrets.token_urlsafe(32))
    env["DATABASE_URL"] = f"postgresql+psycopg://complyr_test:{env['POSTGRES_PASSWORD']}@{pg}:5432/{env['POSTGRES_DB']}"
    env["REDIS_URL"] = f"redis://:{env['VALIDATION_REDIS_PASSWORD']}@{redis}:6379/0"
    env.update(PRAG_REDACTION_SECRET=secrets.token_hex(32), AUTO_PIPELINE_ENABLED="false",
               NVIDIA_API_KEY="", TYPESAFE_API_KEY="", COMPLYR_ENV="development", ORCHESTRATION_BACKEND="postgres")

    def start(name, image, *command, extra=()):
        containers.append(name)
        docker("run", "-d", "--name", name, "--label", f"{LABEL}={run_id}",
               "--network", network, *extra, image, *command, env=env)

    def api_ready(base):
        state = json.loads(docker("inspect", api).stdout)[0]["State"]
        if not state["Running"]:
            raise RuntimeError("Validation API exited during startup")
        return httpx.get(base + "/health", timeout=2).status_code == 200

    try:
        docker("image", "inspect", args.image)
        docker("network", "create", "--label", f"{LABEL}={run_id}", network)
        network_created = True
        start(pg, "postgres:16-alpine", extra=("-e", "POSTGRES_USER", "-e", "POSTGRES_DB", "-e", "POSTGRES_PASSWORD"))
        start(redis, "redis:7-alpine", "sh", "-c",
              'exec redis-server --requirepass "$VALIDATION_REDIS_PASSWORD" --save "" --appendonly no',
              extra=("-e", "VALIDATION_REDIS_PASSWORD"))
        wait_until(lambda: docker("exec", pg, "pg_isready", "-h", "127.0.0.1", "-U", "complyr_test",
                                  "-d", env["POSTGRES_DB"], check=False).returncode == 0,
                   "isolated PostgreSQL")
        variables = ("DATABASE_URL", "REDIS_URL", "PRAG_REDACTION_SECRET", "AUTO_PIPELINE_ENABLED",
                     "NVIDIA_API_KEY", "TYPESAFE_API_KEY", "COMPLYR_ENV", "ORCHESTRATION_BACKEND")
        common = tuple(arg for variable in variables for arg in ("-e", variable))
        start(api, args.image, extra=(*common, "-p", f"127.0.0.1:{args.port}:8000"))
        base = f"http://127.0.0.1:{args.port}"
        wait_until(lambda: api_ready(base), "API migrations and startup")
        start(worker, args.image, "celery", "-A", "app.celery_app:celery_app", "worker", "--loglevel=WARNING",
              "--concurrency=1", extra=common)
        # Real provisioning CLI; capture the disposable secret, never print it.
        created = docker("exec", api, "python", "-m", "app.auth_cli", "create-key", "--tenant-id", "atlas-acceptance",
                         "--tenant-name", "Disposable Atlas acceptance", "--key-name", "acceptance",
                         "--scope", "graph:read", "--scope", "graph:write").stdout.splitlines()
        env["COMPLYR_ATLAS_E2E_KEY"] = created[created.index("API key (shown once):") + 1].strip()
        env["COMPLYR_ATLAS_E2E_URL"] = base
        print(f"Isolated Atlas deployment ready: {base}; actual Redis/Celery/PostgreSQL, no eager tasks", flush=True)
        result = subprocess.run([sys.executable, "-m", "pytest", "tests/test_atlas_live_worker.py", "-q",
                                 "--basetemp", f".test-runs/{prefix}", "-p", "no:cacheprovider"], cwd=ROOT, env=env)
        if result.returncode:
            raise RuntimeError("Real-worker acceptance test failed")
        print("Real upload -> worker -> review -> graph -> Evidence Vault acceptance passed.", flush=True)
        if args.keep:
            print(f"Inspection containers: {api}, {worker}, {pg}, {redis}; network: {network}", flush=True)
        return 0
    except Exception:
        logs = docker("logs", "--tail", "40", api, check=False)
        diagnostic = logs.stdout + logs.stderr
        for variable in ("POSTGRES_PASSWORD", "VALIDATION_REDIS_PASSWORD", "PRAG_REDACTION_SECRET"):
            diagnostic = diagnostic.replace(env[variable], "[REDACTED]")
        print("Validation API diagnostics:\n" + diagnostic, flush=True)
        if args.keep:
            print(f"Kept inspection containers: {api}, {worker}, {pg}, {redis}; network: {network}", flush=True)
        raise
    finally:
        if not args.keep:
            cleanup_run(run_id)
            print("Removed this run's labeled validation containers and anonymous test volumes only.", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
