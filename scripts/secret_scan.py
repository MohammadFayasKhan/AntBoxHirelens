"""Lightweight secret scanner checking repository source files for accidentally pasted keys.

Never scans ``.env``, ``.venv/``, ``node_modules/``, or gitignored candidate data directories.
Exits non-zero if a real-looking Gemini, Groq, OpenAI, or private-key literal is found.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "data",
    "antbox_ai_pack",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
}
SKIP_FILES = {".env"}

SECRET_PATTERNS = (
    ("gemini_key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("groq_key", re.compile(r"gsk_[0-9A-Za-z_\-]{30,}")),
    ("openai_key", re.compile(r"sk-[0-9A-Za-z_\-]{30,}")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)
ALLOWED_EXTENSIONS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".json",
    ".md",
    ".yml",
    ".yaml",
    ".toml",
    ".txt",
    ".example",
    ".sh",
    "",
}


def scan_repo(root: Path = ROOT) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.name in SKIP_FILES or path.suffix not in ALLOWED_EXTENSIONS:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for label, pat in SECRET_PATTERNS:
            for match in pat.finditer(text):
                snippet = match.group(0)
                if "FAKE" in snippet.upper() or "EXAMPLE" in snippet.upper():
                    continue
                line_no = text.count("\n", 0, match.start()) + 1
                findings.append({"file": str(rel), "line": line_no, "pattern": label})
    return findings


def main() -> int:
    findings = scan_repo()
    if findings:
        print(f"SECRET SCAN FAILED: {len(findings)} potential secret(s) detected:")
        for f in findings:
            print(f"  - {f['file']}:{f['line']} ({f['pattern']})")
        return 1
    print("SECRET SCAN PASSED: 0 potential secrets found in repository source files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
