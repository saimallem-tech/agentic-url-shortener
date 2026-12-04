"""Run the engineering workflow with recorded, replayable agent outputs."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from model import plan

ROOT = Path(__file__).resolve().parent
GRAPH = {
    "requirements": [],
    "design": ["requirements"],
    "implement": ["design"],
    "test_plan": ["design"],
    "validate": ["implement", "test_plan"],
    "documentation": ["validate"],
    "release_review": ["documentation"],
}

def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()

class Run:
    def __init__(self, output, resume):
        self.output = output
        output.mkdir(parents=True, exist_ok=resume)
        self.events = []
        self.state = json.loads((output / "state.json").read_text()) if resume else {}
        self.started = time.monotonic()

    def event(self, event, **details):
        self.events.append({"event": event, "elapsed_seconds": round(time.monotonic() - self.started, 3), **details})
        with (self.output / "events.jsonl").open("a") as stream:
            stream.write(json.dumps(self.events[-1]) + "\n")

    def invalidate(self, name):
        pending = {name}
        for stage, dependencies in GRAPH.items():
            if any(dep in pending for dep in dependencies):
                pending.add(stage)
        removed = [stage for stage in GRAPH if stage in pending and stage in self.state]
        for stage in removed:
            del self.state[stage]
        if removed:
            self.event("replan", invalidated=removed, changed_stage=name)

    def stage(self, name, artifact):
        inputs = {dep: self.state[dep] for dep in GRAPH[name]}
        stamp = digest(json.dumps({"artifact": artifact, "inputs": inputs}, sort_keys=True))
        if self.state.get(name) == stamp:
            self.event("stage_reused", stage=name, revision=stamp)
            return
        if name in self.state:
            self.invalidate(name)
        (self.output / f"{name}-{stamp[:12]}.json").write_text(json.dumps({"artifact": artifact, "inputs": inputs}, indent=2))
        self.state[name] = stamp
        self.event("stage_completed", stage=name, revision=stamp, inputs=inputs)
        (self.output / "state.json").write_text(json.dumps(self.state, indent=2))

    def gate(self, name, approved):
        self.event("approval", gate=name, approved=approved, snapshot=dict(self.state))
        if not approved:
            raise RuntimeError(f"Stopped at {name} approval")

def check(candidate, suite, folder):
    (folder / "shortener.py").write_text(candidate)
    result = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "-v", *suite],
        cwd=folder, capture_output=True, text=True, timeout=25,
    )
    return result.returncode, result.stdout + result.stderr

def compile_expiry_change(baseline, change):
    """Translate the approved change into a narrow source edit with fixed syntax."""
    comparison = ">" if change["expiry_comparison"] == ">" else ">="
    condition = f"expires{comparison}?"
    if change["allow_missing_expiry"]:
        condition = f"(expires IS NULL OR {condition})"
    old_sql = "WHERE alias=? RETURNING url"
    old_params = "(alias,),"
    if baseline.count(old_sql) != 1 or baseline.count(old_params) != 1:
        raise RuntimeError("Baseline no longer matches the approved edit locations")
    return baseline.replace(old_sql, f"WHERE alias=? AND {condition} RETURNING url").replace(
        old_params, "(alias, time.time() if now is None else now),"
    )

def execute(run, scenario, args):
    design = scenario["design"]
    requirement = {"request": scenario["request"], "decision": args.decision}
    run.stage("requirements", requirement)
    if args.scenario == "ambiguous" and not args.decision:
        run.stage("design", "Draft: visitor identity and retention are unresolved")
        run.event("clarification_needed", question="Are total redirect counts sufficient without storing visitor identifiers?")
        raise RuntimeError("Resume with an approved analytics decision using --decision aggregate")
    saved_design = run.state.get("design")
    if args.live and saved_design:
        record = run.output / f"design-{saved_design[:12]}.json"
        design = json.loads(record.read_text())["artifact"]
    if args.live and not saved_design:
        try:
            proposed = plan(requirement, design, expiry_change=args.scenario == "brownfield")
        except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as error:
            run.event("model_fallback", error_type=type(error).__name__)
            if not args.allow_replay_fallback:
                raise RuntimeError("Live planning failed. Review provider configuration or explicitly allow replay fallback.") from error
        else:
            design = {"reference_design": design, "live_proposal": proposed}
            run.event("model_plan_received")
    run.stage("design", design)
    run.gate("implementation", args.approve_design)

    current = (ROOT / "shortener.py").read_text()
    predicate = " AND (expires IS NULL OR expires>?)"
    baseline = current.replace(predicate, "").replace(
        '(alias, time.time() if now is None else now),', '(alias,),'
    )
    if args.scenario != "brownfield":
        baseline = ""
    candidate = current if args.scenario != "brownfield" else baseline
    suite = list(scenario["tests"])
    generated = design["live_proposal"]["test"] if isinstance(design, dict) else None
    change = design["live_proposal"].get("change") if generated else None
    if change:
        current = compile_expiry_change(baseline, change)
        (run.output / "application-change.diff").write_text("".join(difflib.unified_diff(
            baseline.splitlines(keepends=True), current.splitlines(keepends=True),
            fromfile="before/shortener.py", tofile="after/shortener.py",
        )))
        run.event("change_compiled", operation=change["operation"], candidate_sha256=digest(current))
        suite.append("test_shortener.ShortenerTests.test_redirect_expiration_boundary")
    if generated:
        suite.append("test_shortener.ShortenerTests.test_generated_contract")
        (run.output / "generated-contract.json").write_text(json.dumps(generated, indent=2))
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        (folder / "test_shortener.py").write_text((ROOT / "test_shortener.py").read_text())
        if generated:
            (folder / "generated-contract.json").write_text(json.dumps(generated))
        with ThreadPoolExecutor(max_workers=2) as pool:
            implementation = pool.submit(digest, candidate)
            test_plan = pool.submit(lambda: [{"test": name} for name in suite])
            run.stage("implement", {"candidate_sha256": implementation.result(), "source": "recorded agent artifact"})
            run.stage("test_plan", {"tests": test_plan.result(), "generated_contract": generated})
        failed_at = None
        try:
            for attempt in range(1, 3):
                code, report = check(candidate, suite, folder)
                (run.output / f"tests-attempt-{attempt}.txt").write_text(report)
                run.event("validation", attempt=attempt, exit_code=code)
                if code == 0:
                    break
                if attempt == 2:
                    raise RuntimeError("Validation failed after retry")
                failed_at = time.monotonic()
                run.event("retry", reason="Regression test failed", fallback="Apply compiled model change" if change else "Use recorded repair candidate")
                candidate = current
                run.stage("implement", {"candidate_sha256": digest(candidate), "source": "compiled model change" if change else "recorded repair artifact"})
            run.stage("validate", {"attempts": attempt, "passed": True})
            run.stage("documentation", {"design": design, "tests": suite, "release": "local prototype package"})
            run.gate("release_ready", args.approve_release)
            run.stage("release_review", {"approved": True, "candidate_sha256": digest(candidate)})
            (run.output / "candidate.py").write_text(candidate)
        except (RuntimeError, subprocess.TimeoutExpired):
            candidate_path = folder / "shortener.py"
            if baseline:
                candidate_path.write_text(baseline)
            else:
                candidate_path.unlink(missing_ok=True)
            run.event("rollback", scope="isolated candidate", baseline_sha256=digest(baseline))
            raise
        return None if failed_at is None else round(time.monotonic() - failed_at, 3)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", choices=["greenfield", "brownfield", "ambiguous"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--approve-design", action="store_true")
    parser.add_argument("--approve-release", action="store_true")
    parser.add_argument("--decision", choices=["aggregate"])
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--allow-replay-fallback", action="store_true")
    args = parser.parse_args()
    scenario = json.loads((ROOT / "scenarios" / f"{args.scenario}.json").read_text())
    run = Run(args.out, args.resume)
    manifest = run.output / "run.json"
    identity = {"scenario": args.scenario, "mode": "live planning" if args.live else "recorded replay"}
    if args.resume:
        if json.loads(manifest.read_text()) != identity:
            parser.error("Resume with the original scenario and mode")
        (run.output / "candidate.py").unlink(missing_ok=True)
    else:
        manifest.write_text(json.dumps(identity, indent=2))
    run.event("graph", dependencies=GRAPH, resumed=args.resume, **identity)
    recovery = None
    try:
        recovery = execute(run, scenario, args)
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        run.event("safe_stop", reason=str(error))
        success = False
    else:
        success = True
    metrics = {
        "success": success,
        "retries": sum(e["event"] == "retry" for e in run.events),
        "rollbacks": sum(e["event"] == "rollback" for e in run.events),
        "recovery_seconds": recovery,
        "duration_seconds": round(time.monotonic() - run.started, 3),
    }
    (run.output / "metrics.json").write_text(json.dumps(metrics, indent=2))
    print(json.dumps(metrics))
    return 0 if success else 1

if __name__ == "__main__":
    sys.exit(main())
