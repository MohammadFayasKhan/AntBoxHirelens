"""Print non-secret health and configuration status for Gemini, Groq, and Mock providers."""

from __future__ import annotations

import json

from app.config import Settings
from app.services.llm.router import LLMRouter


def main() -> int:
    settings = Settings()
    router = LLMRouter.from_settings(settings)
    status = router.get_provider_status()
    print(json.dumps(status, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
