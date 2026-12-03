"""Stage runner: one run ID, stages in order, gates after every stage, reports always.

    queued -> running -> succeeded | blocked (a block gate failed) | failed (an error)

Whatever the outcome, the run closes the same way (steps i to l): every gate is
recorded, the validation report and the consolidated project report are written,
and the run manifest is saved next to them and in the `runs` table.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine

from qrp.artefacts import ArtifactStore
from qrp.config import ProjectConfig
from qrp.logs import current_run_id, get_logger
from qrp.manifest import build_manifest, code_version, new_run_id
from qrp.reporting.render import Section, para, render_report
from qrp.stages import DEFAULT_STAGES, Stage
from qrp.storage import repository as repo
from qrp.validation.gates import GateResult, evaluate, not_evaluated

log = get_logger("qrp.pipeline")


def json_safe(obj: Any) -> Any:
    """NaN/inf are not valid JSON (PostgreSQL JSONB rejects them): store them as null."""
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    if isinstance(obj, dict):
        return {k: json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [json_safe(v) for v in obj]
    return obj


@dataclass
class RunContext:
    run_id: str
    config: ProjectConfig
    engine: Engine
    store: ArtifactStore
    state: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)
    sections: dict[str, list[Section]] = field(default_factory=dict)
    artefacts: dict[str, str] = field(default_factory=dict)
    plugins: dict[str, str] = field(default_factory=dict)
    snapshot: dict[str, Any] | None = None
    status: str = "running"

    @property
    def prefix(self) -> str:
        return ArtifactStore.run_prefix(self.config.project, self.run_id)

    def save(self, name: str, key: str, kind: str) -> None:
        self.artefacts[name] = key
        repo.record_artefact(self.engine, self.run_id, name, key, kind)

    def add_section(self, report: str, section: Section) -> None:
        self.sections.setdefault(report, []).append(section)

    def header(self) -> dict[str, Any]:
        code = code_version()
        return {
            "run_id": self.run_id,
            "project": self.config.project,
            "status": self.status,
            "snapshot_id": (self.snapshot or {}).get("snapshot_id"),
            "model": self.plugins.get("model", self.config.model.name),
            "code_version": f"{code['version']} ({code['git_sha']})",
            "config_hash": self.config.config_hash(),
        }

    def write_report(
        self,
        name: str,
        title: str,
        groups: list[str],
        gates: list[dict] | None = None,
        manifest: dict | None = None,
        lead: Section | None = None,
    ) -> None:
        sections = ([lead] if lead else []) + [s for g in groups for s in self.sections.get(g, [])]
        html = render_report(
            title=title, run=self.header(), sections=sections, gates=gates, manifest=manifest
        )
        key = self.store.write_text(f"{self.prefix}/reports/{name}", html)
        self.save(name, key, "report")


def submit_run(engine: Engine, cfg: ProjectConfig, status: str = "queued") -> str:
    run_id = new_run_id()
    repo.create_run(
        engine, run_id, cfg.project, cfg.model_dump(mode="json"), cfg.config_hash(), status
    )
    return run_id


def execute_run(
    engine: Engine,
    store: ArtifactStore,
    run_id: str,
    cfg: ProjectConfig,
    stages: list[Stage] | None = None,
) -> dict[str, Any]:
    token = current_run_id.set(run_id)
    started = datetime.now(UTC)
    ctx = RunContext(run_id=run_id, config=cfg, engine=engine, store=store)
    pending = list(cfg.gates)
    results: list[GateResult] = []
    stage_log: list[dict[str, Any]] = []
    status, error = "succeeded", None
    log.info("run started", extra={"extra_fields": {"project": cfg.project}})

    for seq, stage in enumerate(stages or DEFAULT_STAGES, start=1):
        t0 = time.perf_counter()
        try:
            metrics = stage.run(ctx)
        except Exception as exc:  # recorded, reported, and the run closes as failed
            secs = time.perf_counter() - t0
            status, error = "failed", f"{stage.name}: {type(exc).__name__}: {exc}"
            log.exception("stage failed", extra={"extra_fields": {"stage": stage.name}})
            repo.record_stage(
                engine,
                run_id,
                stage=stage.name,
                seq=seq,
                status="failed",
                seconds=secs,
                metrics=None,
            )
            stage_log.append(
                {
                    "stage": stage.name,
                    "steps": stage.steps,
                    "status": "failed",
                    "seconds": round(secs, 3),
                }
            )
            break
        secs = time.perf_counter() - t0
        ctx.metrics.update({f"{stage.name}.{k}": float(v) for k, v in metrics.items()})
        repo.record_stage(
            engine,
            run_id,
            stage=stage.name,
            seq=seq,
            status="succeeded",
            seconds=secs,
            metrics=json_safe(metrics),
        )
        stage_log.append(
            {
                "stage": stage.name,
                "steps": stage.steps,
                "status": "succeeded",
                "seconds": round(secs, 3),
            }
        )
        log.info("stage finished", extra={"extra_fields": {"stage": stage.name, "s": secs}})

        # Gates run as soon as their metric exists: fail fast, before bad data spreads.
        for gate in list(pending):
            result = evaluate(gate, ctx.metrics)
            if result is not None:
                pending.remove(gate)
                results.append(result)
        if any(r.outcome == "fail" for r in results):
            status = "blocked"
            log.warning("blocking gate failed; stopping run")
            break

    results += [not_evaluated(g) for g in pending]
    ctx.status = status
    manifest = _close_run(ctx, results, stage_log, started, error)
    current_run_id.reset(token)
    return manifest


def _close_run(
    ctx: RunContext,
    results: list[GateResult],
    stage_log: list[dict[str, Any]],
    started: datetime,
    error: str | None,
) -> dict[str, Any]:
    """Steps i to l, run for every outcome."""
    gates = [json_safe(r.to_dict()) for r in results]
    repo.record_gates(ctx.engine, ctx.run_id, gates)

    counts = {k: sum(g["outcome"] == k for g in gates) for k in ("pass", "warn", "fail")}
    verdict = {
        "succeeded": "All blocking gates passed.",
        "blocked": "A blocking gate failed, so the run stopped before later stages.",
        "failed": f"The run failed with an error: {error}",
    }[ctx.status]
    lead = Section(
        "Outcome",
        "i",
        para(
            f"{verdict} {counts['pass']} passed, {counts['warn']} warned, "
            f"{counts['fail']} failed, {len(gates) - sum(counts.values())} not evaluated."
        ),
    )
    ctx.write_report("validation.html", "Validation report", [], gates=gates, lead=lead)

    finished = datetime.now(UTC)
    manifest_key = f"{ctx.prefix}/manifest.json"
    ctx.artefacts["manifest.json"] = manifest_key
    ctx.artefacts["project_report.html"] = f"{ctx.prefix}/reports/project_report.html"
    manifest = json_safe(
        build_manifest(
            run_id=ctx.run_id,
            project=ctx.config.project,
            status=ctx.status,
            config=ctx.config.model_dump(mode="json"),
            config_hash=ctx.config.config_hash(),
            snapshot=ctx.snapshot,
            plugins=ctx.plugins,
            stages=stage_log,
            gates=gates,
            artefacts=dict(sorted(ctx.artefacts.items())),
            started_at=started,
            finished_at=finished,
            error=error,
        )
    )
    ctx.store.write_json(manifest_key, manifest)
    ctx.save("manifest.json", manifest_key, "manifest")
    ctx.write_report(
        "project_report.html",
        f"Project report: {ctx.config.project}",
        ["data_quality", "analytics"],
        gates=gates,
        manifest=manifest,
        lead=lead,
    )
    repo.update_run(
        ctx.engine,
        ctx.run_id,
        status=ctx.status,
        finished_at=finished,
        manifest=json.loads(json.dumps(manifest, default=str)),
        code=manifest["code"],
        error=error,
    )
    log.info("run finished", extra={"extra_fields": {"status": ctx.status}})
    return manifest
