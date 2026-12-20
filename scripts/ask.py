"""Chat with OptiBot from the terminal (Gemini File Search).

    python scripts/ask.py "How do I add a YouTube video?"
    python scripts/ask.py            # interactive

Needs GEMINI_API_KEY (or API_KEY) and STORE_ID in the environment / .env. GEMINI_MODEL is optional.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

from kbsync.assistant import DEFAULT_MODEL, ask  # noqa: E402


def main() -> int:
    load_dotenv()
    sys.stdout.reconfigure(encoding="utf-8")
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or os.getenv("API_KEY")
    store = os.getenv("STORE_ID")
    model = os.getenv("GEMINI_MODEL") or DEFAULT_MODEL
    if not key or not store:
        print("Set GEMINI_API_KEY and STORE_ID (run main.py first; it prints the store id).", file=sys.stderr)
        return 1

    from google import genai
    from google.genai import errors

    client = genai.Client(api_key=key)
    questions = [" ".join(sys.argv[1:])] if len(sys.argv) > 1 else None
    print(f"OptiBot · model={model} · store={store}\n")
    while True:
        q = questions.pop(0) if questions else input("You: ").strip()
        if not q or q.lower() in {"exit", "quit"}:
            return 0
        try:
            answer = ask(client, store, q, model)
        except errors.APIError as exc:
            print(f"API error: {exc}", file=sys.stderr)
            if getattr(exc, "code", None) == 404:
                names = [
                    m.name for m in client.models.list() if "generateContent" in (m.supported_actions or [])
                ]
                print(
                    "Available models: " + ", ".join(n.removeprefix("models/") for n in names),
                    file=sys.stderr,
                )
            return 1
        print(f"You: {q}\n" if questions is not None else "", end="")
        print(f"OptiBot:\n{answer.text}\n")
        if answer.citations:
            print("Sources:")
            for c in answer.citations:
                print(f"  - {c.title}\n    {c.url}")
            print()
        if questions is not None and not questions:
            return 0


if __name__ == "__main__":
    sys.exit(main())
