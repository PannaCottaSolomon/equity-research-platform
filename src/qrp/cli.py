"""Command line. One image, several roles: `qrp api`, `qrp worker`, `qrp dashboard`."""

from __future__ import annotations

import sys
from pathlib import Path

import typer

from qrp import registry
from qrp.artefacts import ArtifactStore
from qrp.config import load_config
from qrp.logs import configure
from qrp.settings import get_settings
from qrp.storage.db import get_engine, init_db

app = typer.Typer(add_completion=False, help="Quant research platform (sample).")


def _setup():
    s = get_settings()
    configure(s.log_level)
    engine = get_engine()
    init_db(engine)
    return s, engine, ArtifactStore(s.artifact_root)


@app.command("init-db")
def init_db_cmd() -> None:
    """Create the database schema (production: Alembic migrations)."""
    _setup()
    typer.echo("Database schema ready.")


@app.command()
def run(
    config: Path = typer.Argument(..., exists=True, help="Project YAML"),
    queue: bool = typer.Option(False, help="Only enqueue; a worker will run it"),
) -> None:
    """Run a project end to end (or enqueue it for the workers)."""
    from qrp.pipeline import execute_run, submit_run

    s, engine, store = _setup()
    cfg = load_config(config)
    if queue:
        typer.echo(f"Queued run {submit_run(engine, cfg)}")
        return
    run_id = submit_run(engine, cfg, status="running")
    manifest = execute_run(engine, store, run_id, cfg)

    typer.echo(f"\nRun {run_id}: {manifest['status'].upper()}")
    for st in manifest["stages"]:
        typer.echo(
            f"  {st['stage']:<14} steps {st['steps']:<8} {st['status']:<10} {st['seconds']}s"
        )
    g = manifest["gates"]
    typer.echo(
        f"  gates: {g['pass']} pass, {g['warn']} warn, {g['fail']} fail, "
        f"{g['not_evaluated']} not evaluated"
    )
    report = store.path(manifest["artefacts"]["project_report.html"])
    typer.echo(f"  project report: {report}")
    if manifest["status"] != "succeeded":
        raise typer.Exit(code=1)


@app.command()
def worker(
    once: bool = typer.Option(False, help="Process at most one run, then exit"),
    poll: float = typer.Option(2.0, help="Seconds between polls when idle"),
) -> None:
    """Take queued runs from the database and execute them."""
    from qrp.worker import process_one, run_forever

    _, engine, store = _setup()
    if once:
        typer.echo(process_one(engine, store) or "Queue empty.")
    else:
        run_forever(engine, store, poll)


@app.command()
def plugins() -> None:
    """List installed data sources and research models."""
    for kind in ("sources", "models"):
        typer.echo(f"{kind}: {', '.join(registry.available(kind))}")


@app.command()
def doctor(
    config: Path | None = typer.Option(None, help="Also validate this project YAML"),
    require_native: bool = typer.Option(False, help="Fail unless the C++ kernels are active"),
):
    """Check the environment before the first run: database, storage, plugins, config."""
    ok = True

    def check(label: str, fn) -> None:
        nonlocal ok
        try:
            detail = fn()
            typer.echo(f"[ok]   {label}{f': {detail}' if detail else ''}")
        except Exception as exc:
            ok = False
            typer.echo(f"[FAIL] {label}: {type(exc).__name__}: {exc}")

    s = get_settings()
    check("database", lambda: (init_db(get_engine()), get_engine().url.render_as_string())[1])
    check("artefact store", lambda: ArtifactStore(s.artifact_root).write_text(".doctor", "ok"))
    for name in registry.available("sources"):
        check(f"source plugin '{name}'", lambda n=name: type(registry.get_source(n)).__name__)
    for name in registry.available("models"):
        check(f"model plugin '{name}'", lambda n=name: registry.get_model(n).version)
    if config:
        check(f"config {config}", lambda: load_config(config).config_hash()[:19])

    def kernels() -> str:
        from qrp.manifest import code_version

        active = code_version()["kernels"]
        if require_native and not active.startswith("cpp"):
            raise RuntimeError("C++ kernels not loaded (pip install ./native; check libgomp)")
        return active

    check("compute kernels", kernels)
    raise typer.Exit(code=0 if ok else 1)


@app.command()
def api(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve the REST API."""
    import uvicorn

    configure(get_settings().log_level)
    uvicorn.run("qrp.api.main:app", host=host, port=port, log_config=None)


@app.command()
def dashboard(host: str = "127.0.0.1", port: int = 8501) -> None:
    """Serve the Streamlit dashboard (talks to the API only)."""
    from streamlit.web import cli as stcli

    path = Path(__file__).parent / "dashboard" / "app.py"
    sys.argv = [
        "streamlit",
        "run",
        str(path),
        "--server.port",
        str(port),
        "--server.address",
        host,  # localhost by default; Compose passes 0.0.0.0 inside the container
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
    ]
    sys.exit(stcli.main())


if __name__ == "__main__":
    app()
