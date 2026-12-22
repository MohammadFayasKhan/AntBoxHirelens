"""Build a clean, allowlist-only submission package at /Users/fayaskhan/Desktop/AntBox_SUBMISSION.

Uses an explicit allowlist so private source data (``antbox_ai_pack/``), the assignment PDF,
external design references (``design/``), ``.env`` credentials, local DuckDB files containing
real candidate records, ``.venv/``, ``node_modules/``, and caches can NEVER leak into the package.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

SOURCE_ROOT = Path("/Users/fayaskhan/Desktop/AntBox")
DEST_ROOT = Path("/Users/fayaskhan/Desktop/AntBox_SUBMISSION")

ALLOW_FILES = (
    "README.md",
    "ASSUMPTIONS.md",
    "AI_USAGE.md",
    "EVAL_REPORT.md",
    "pyproject.toml",
    "Makefile",
    ".env.example",
    ".gitignore",
    ".dockerignore",
    "Dockerfile",
    "docker-compose.yml",
)

ALLOW_DIRS = (
    "app",
    "evals",
    "prompts",
    "scripts",
    "tests",
    "docs",
    "reports",
    ".github",
)

SKIP_DIR_NAMES = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "node_modules",
    "dist",
    ".venv",
    "venv",
    ".git",
}
SKIP_FILE_NAMES = {".DS_Store", ".env", "INTERVIEW_GUIDE.md", "BASELINE_AUDIT.md"}
SKIP_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".pyd",
    ".log",
    ".tmp",
    ".duckdb",
    ".wal",
    ".pdf",
    ".jpeg",
    ".jpg",
    ".png",
}


def _should_skip(rel_path: Path) -> bool:
    if any(part in SKIP_DIR_NAMES for part in rel_path.parts):
        return True
    if rel_path.name in SKIP_FILE_NAMES:
        return True
    if rel_path.suffix.lower() in SKIP_SUFFIXES:
        return True
    return False


def _copy_tree_filtered(src_dir: Path, dst_dir: Path, *, root: Path) -> int:
    copied = 0
    for item in sorted(src_dir.rglob("*")):
        rel_inside = item.relative_to(src_dir)
        rel_full = item.relative_to(root)
        if _should_skip(rel_full):
            continue
        target = dst_dir / rel_inside
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            copied += 1
    return copied


def build_package(src: Path = SOURCE_ROOT, dst: Path = DEST_ROOT) -> dict[str, object]:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)

    file_count = 0
    for fname in ALLOW_FILES:
        f_src = src / fname
        if f_src.is_file():
            shutil.copy2(f_src, dst / fname)
            file_count += 1

    for dname in ALLOW_DIRS:
        d_src = src / dname
        if d_src.is_dir():
            file_count += _copy_tree_filtered(d_src, dst / dname, root=src)

    # Copy frontend source + lockfile without node_modules or dist.
    fe_src = src / "frontend"
    if fe_src.is_dir():
        file_count += _copy_tree_filtered(fe_src, dst / "frontend", root=src)

    # Strict post-build audit confirming zero forbidden paths exist.
    forbidden_hits: list[str] = []
    forbidden_names = {
        ".env",
        "antbox_ai_pack",
        "design",
        "node_modules",
        ".venv",
        "dist",
        "__pycache__",
        ".DS_Store",
        "INTERVIEW_GUIDE.md",
    }
    for p in dst.rglob("*"):
        rel = p.relative_to(dst)
        if any(part in forbidden_names for part in rel.parts):
            forbidden_hits.append(str(rel))
        elif p.is_file() and p.suffix.lower() in {
            ".pdf",
            ".jpeg",
            ".jpg",
            ".png",
            ".duckdb",
            ".log",
        }:
            forbidden_hits.append(str(rel))
        elif p.is_file() and "labels" in rel.parts and "dev" in rel.parts:
            forbidden_hits.append(str(rel))

    required = [
        "README.md",
        "ASSUMPTIONS.md",
        "AI_USAGE.md",
        "EVAL_REPORT.md",
        ".env.example",
        "prompts/resume_extraction_v1.txt",
        "prompts/inbox_triage_v1.txt",
        "evals/runner.py",
        "evals/extra_cases.json",
        "scripts/seed_synthetic_demo.py",
        "frontend/package-lock.json",
        "Dockerfile",
        ".dockerignore",
    ]
    missing = [r for r in required if not (dst / r).exists()]

    # Compute a deterministic SHA-256 digest across all copied files so reviewers can verify integrity.
    manifest_hash = hashlib.sha256()
    for p in sorted(dst.rglob("*")):
        if p.is_file():
            manifest_hash.update(str(p.relative_to(dst)).encode("utf-8"))
            manifest_hash.update(b"\0")
            manifest_hash.update(hashlib.sha256(p.read_bytes()).digest())

    return {
        "destination": str(dst),
        "total_files_copied": file_count,
        "manifest_sha256": manifest_hash.hexdigest(),
        "forbidden_hits": forbidden_hits,
        "missing_required": missing,
        "demo_db_included": False,
        "demo_db_note": "Excluded binary DuckDB; reproducible synthetic generator included at scripts/seed_synthetic_demo.py.",
        "clean": not forbidden_hits and not missing,
    }


def main() -> int:
    result = build_package()
    print(json.dumps(result, indent=2))
    return 0 if result["clean"] else 1


if __name__ == "__main__":
    sys.exit(main())
