"""Per-run backups and logs under <repo>/.harness/runs/<run_id>/, so any run can be undone.

This works in repos without git and never creates commits on your behalf.
"""

from __future__ import annotations

import json
import secrets
import time
from pathlib import Path


def harness_dir(repo: Path) -> Path:
    d = Path(repo) / ".harness"
    d.mkdir(exist_ok=True)
    gi = d / ".gitignore"
    if not gi.exists():
        gi.write_text("*\n")
    return d


class Journal:
    def __init__(self, repo: Path | str, run_id: str | None = None):
        self.repo = Path(repo)
        self.run_id = run_id or time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
        self.dir = harness_dir(self.repo) / "runs" / self.run_id
        (self.dir / "backup").mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.dir / "manifest.json"
        self.manifest = {"run_id": self.run_id, "files": {}}
        self._save()

    def _save(self):
        self.manifest_path.write_text(json.dumps(self.manifest, indent=2))

    def record(self, originals: dict[str, str | None], paths: list[str]) -> None:
        """Back up the pre-run content of each path the first time this run touches it."""
        for rel in paths:
            if rel in self.manifest["files"]:
                continue
            original = originals.get(rel)
            created = original is None
            if not created:
                dest = self.dir / "backup" / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(original)
            self.manifest["files"][rel] = {"created": created}
        self._save()

    def log(self, kind: str, **data) -> None:
        with open(self.dir / "log.jsonl", "a") as f:
            f.write(json.dumps({"t": round(time.time(), 3), "kind": kind, **data}) + "\n")


def latest_run(repo: Path | str) -> str | None:
    runs = Path(repo) / ".harness" / "runs"
    if not runs.exists():
        return None
    ids = sorted(p.name for p in runs.iterdir() if (p / "manifest.json").exists())
    return ids[-1] if ids else None


def undo_run(repo: Path | str, run_id: str | None = None) -> list[str]:
    repo = Path(repo)
    run_id = run_id or latest_run(repo)
    if run_id is None:
        return []
    d = repo / ".harness" / "runs" / run_id
    manifest = json.loads((d / "manifest.json").read_text())
    restored = []
    for rel, info in manifest["files"].items():
        target = repo / rel
        if info["created"]:
            if target.exists():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((d / "backup" / rel).read_text())
        restored.append(rel)
    return sorted(restored)
