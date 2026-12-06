"""Run the live dashboard browser suite against a disposable localhost test cluster."""

import os
from pathlib import Path
from secrets import token_urlsafe
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / "frontend"
WEB = "http://127.0.0.1:3002"
API = "http://127.0.0.1:3800"
ANALYTICS = "http://127.0.0.1:3801"


def seed():
    from app.bi.fixtures import seed as seed_fixture
    from app.bi.snapshot import snapshot
    from app.db import Membership, Session, Store, Tenant

    with Session.begin() as db:
        if db.get(Tenant, "bi-browser") is None:
            db.add(Tenant(id="bi-browser", name="Dashboard E2E"))
            db.flush()
            db.add_all(
                [
                    Store(
                        id="fixture",
                        tenant_id="bi-browser",
                        name="Loja de teste",
                        slug="bi-browser-owner",
                    ),
                    Store(
                        id="manager-store",
                        tenant_id="bi-browser",
                        name="Loja gerente",
                        slug="bi-browser-manager",
                    ),
                ]
            )
            db.flush()
            for store_id, role in [("fixture", "owner"), ("manager-store", "manager")]:
                db.add(
                    Membership(
                        subject="demo-owner",
                        name="Usuário de teste",
                        tenant_id="bi-browser",
                        store_id=store_id,
                        role=role,
                    )
                )
        seed_fixture(db, "bi-browser", "fixture", "demo-owner")
    snapshot("bi-browser", "fixture", force=True)


def wait_for(services):
    deadline = monotonic() + 60
    for process, url in services:
        while monotonic() < deadline and process.poll() is None:
            try:
                with urlopen(url, timeout=2):
                    break
            except (URLError, OSError, TimeoutError):
                sleep(0.25)
        else:
            raise RuntimeError(f"Local test service failed to start at {url}")


def main():
    url = make_url(os.environ.get("DATABASE_URL", ""))
    if (
        url.get_backend_name() != "postgresql"
        or url.host not in {"localhost", "127.0.0.1"}
        or not (url.database or "").endswith("_test")
    ):
        raise SystemExit(
            "Set DATABASE_URL to a disposable PostgreSQL database on localhost ending in _test."
        )
    next_cli = FRONTEND / "node_modules/next/dist/bin/next"
    if not next_cli.is_file():
        raise SystemExit(
            "Install the locked frontend dependencies first with npm --prefix frontend ci."
        )

    token = token_urlsafe(24)
    with TemporaryDirectory(prefix="fq-bi-browser-") as temp:
        env = {
            **os.environ,
            "POSTGRES_PASSWORD": token,
            "APP_DATABASE_PASSWORD": token,
            "INTERNAL_API_KEY": token_urlsafe(24),
            "ANALYTICS_DATA_DIR": str(Path(temp) / "analytics"),
            "ANALYTICS_URL": ANALYTICS,
            "API_URL": API,
            "FQ_ENV": "test",
            "ALLOW_DEMO_AUTH": "true",
            "DEMO_TOKEN": token,
            "NEXT_PUBLIC_DEMO_TOKEN": token,
            "NEXT_TELEMETRY_DISABLED": "1",
            "BI_TEST_URL": WEB,
            "BI_TEST_STORE": "fixture",
            "BI_TEST_MANAGER_STORE": "manager-store",
            "BI_TEST_API_TOKEN": token,
        }
        env.pop("BI_TEST_API_PROXY", None)
        subprocess.run(
            [sys.executable, "-m", "app.migrate"], cwd=BACKEND, env=env, check=True
        )
        os.environ["ANALYTICS_DATA_DIR"] = env["ANALYTICS_DATA_DIR"]
        seed()

        api_env = {
            **env,
            "DATABASE_URL": url.set(
                username="franquiliza_app",
                password=token,
            ).render_as_string(hide_password=False),
        }
        commands = [
            (
                "analytics",
                BACKEND,
                env,
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app.analytics_server:app",
                    "--port",
                    "3801",
                ],
                f"{ANALYTICS}/health",
            ),
            (
                "api",
                BACKEND,
                api_env,
                [sys.executable, "-m", "uvicorn", "app.main:app", "--port", "3800"],
                f"{API}/health",
            ),
            (
                "web",
                FRONTEND,
                env,
                [
                    "node",
                    str(next_cli),
                    "dev",
                    "--hostname",
                    "127.0.0.1",
                    "--port",
                    "3002",
                ],
                f"{WEB}/gestao",
            ),
        ]
        services = []
        paths = []
        try:
            for name, cwd, service_env, command, health in commands:
                path = Path(temp) / f"{name}.log"
                paths.append(path)
                with path.open("w") as log:
                    process = subprocess.Popen(
                        command,
                        cwd=cwd,
                        env=service_env,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                services.append((process, health))
            wait_for(services)
            subprocess.run(
                ["npm", "run", "test:bi", "--", *sys.argv[1:]],
                cwd=FRONTEND,
                env=env,
                check=True,
            )
        except (RuntimeError, subprocess.CalledProcessError):
            for path in paths:
                print(
                    f"\n{path.stem} log:\n"
                    + "\n".join(path.read_text().splitlines()[-15:]),
                    file=sys.stderr,
                )
            raise
        finally:
            for process, _ in reversed(services):
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()


if __name__ == "__main__":
    sys.path.insert(0, str(BACKEND))
    main()
