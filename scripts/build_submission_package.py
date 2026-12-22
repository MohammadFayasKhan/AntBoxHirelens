"""Build a clean, allowlist-only submission package and zip archive for Google Drive.

Outputs:
- Clean folder: ``/Users/fayaskhan/Desktop/AntBox_SUBMISSION``
- Clean zip:    ``/Users/fayaskhan/Desktop/AntBoxHireLens_Submission.zip``

Uses an explicit allowlist so private source data (``data/raw/``, ``antbox_ai_pack/``),
the confidential assignment PDF, ``.env`` credentials, local DuckDB files containing
candidate records, ``.venv/``, ``node_modules/``, caches, and large screen-recording
videos (uploaded separately to the same Drive folder) can NEVER leak into the archive.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

SOURCE_ROOT = Path("/Users/fayaskhan/Desktop/AntBox")
DEST_ROOT = Path("/Users/fayaskhan/Desktop/AntBox_SUBMISSION")
ZIP_PATH = Path("/Users/fayaskhan/Desktop/AntBoxHireLens_Submission.zip")
ZIP_TOP_DIR = "AntBoxHireLens"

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
    "logo.webp",
    "AntBoxHireLensScreenRecording.MP4",
)

ALLOW_DIRS = (
    "app",
    "evals",
    "prompts",
    "scripts",
    "tests",
    "docs",
    "reports",
    "pics",
    ".github",
)

# Asset paths explicitly allowed to keep their .png/.webp branding & README screenshots.
ALLOW_IMAGE_PREFIXES = (
    Path("pics"),
    Path("frontend/public/branding"),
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
SKIP_FILE_NAMES = {
    ".DS_Store",
    ".env",
    "INTERVIEW_GUIDE.md",
    "BASELINE_AUDIT.md",
    "theantbox_logo.jpeg",
}
SKIP_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".pyd",
    ".log",
    ".tmp",
    ".duckdb",
    ".wal",
    ".pdf",
    ".tsbuildinfo",
}
BLOCKED_IMAGE_SUFFIXES = {".jpeg", ".jpg", ".png"}


def _is_allowed_image(rel_path: Path) -> bool:
    return any(
        rel_path == prefix or prefix in rel_path.parents for prefix in ALLOW_IMAGE_PREFIXES
    )


def _should_skip(rel_path: Path) -> bool:
    if any(part in SKIP_DIR_NAMES for part in rel_path.parts):
        return True
    if rel_path.name in SKIP_FILE_NAMES:
        return True
    suffix = rel_path.suffix.lower()
    if suffix in SKIP_SUFFIXES:
        return True
    if suffix in BLOCKED_IMAGE_SUFFIXES and not _is_allowed_image(rel_path):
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


def build_package(
    src: Path = SOURCE_ROOT,
    dst: Path = DEST_ROOT,
    zip_path: Path | None = ZIP_PATH,
) -> dict[str, object]:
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

    # Copy frontend source + lockfile + required branding/vendor assets (no node_modules/dist).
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
        "BASELINE_AUDIT.md",
    }
    for p in dst.rglob("*"):
        rel = p.relative_to(dst)
        if any(part in forbidden_names for part in rel.parts):
            forbidden_hits.append(str(rel))
        elif p.is_file() and p.suffix.lower() in SKIP_SUFFIXES:
            forbidden_hits.append(str(rel))
        elif (
            p.is_file()
            and p.suffix.lower() in BLOCKED_IMAGE_SUFFIXES
            and not _is_allowed_image(rel)
        ):
            forbidden_hits.append(str(rel))
        elif p.is_file() and "labels" in rel.parts and "dev" in rel.parts:
            forbidden_hits.append(str(rel))

    required = [
        "README.md",
        "ASSUMPTIONS.md",
        "AI_USAGE.md",
        "EVAL_REPORT.md",
        ".env.example",
        "logo.webp",
        "AntBoxHireLensScreenRecording.MP4",
        "prompts/resume_extraction_v1.txt",
        "prompts/inbox_triage_v1.txt",
        "prompts/assistant_v1.txt",
        "prompts/voice_summary_v1.txt",
        "evals/runner.py",
        "evals/extra_cases.json",
        "evals/eval_results.json",
        "scripts/seed_synthetic_demo.py",
        "frontend/package-lock.json",
        "frontend/public/branding/antbox.png",
        "frontend/public/branding/logo.webp",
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

    zip_bytes = 0
    zip_entries = 0
    if zip_path is not None and not forbidden_hits and not missing:
        if zip_path.exists():
            zip_path.unlink()
        with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(dst.rglob("*")):
                if p.is_file():
                    arcname = f"{ZIP_TOP_DIR}/{p.relative_to(dst).as_posix()}"
                    # Store already-compressed MP4 directly for fast, lossless archiving.
                    compress = zipfile.ZIP_STORED if p.suffix.lower() == ".mp4" else zipfile.ZIP_DEFLATED
                    zf.write(p, arcname=arcname, compress_type=compress)
                    zip_entries += 1
        zip_bytes = zip_path.stat().st_size

    return {
        "destination": str(dst),
        "zip_path": str(zip_path) if zip_path is not None else None,
        "zip_size_mb": round(zip_bytes / (1024 * 1024), 2),
        "zip_entries": zip_entries,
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
