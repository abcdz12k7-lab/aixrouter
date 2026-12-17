import json
import os
import sys
import time
import urllib.request

BASE = os.environ.get("PROBE_BASE", "http://127.0.0.1:18099/v1")
KEY = os.environ["GATEWAY_API_KEY"]
MODEL = os.environ.get("PROBE_MODEL", "gemini-3.6-flash")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PROMPTS = [
    ("25x16", "Calculate 25 x 16. Reply with only the number."),
    ("reverse-python",
     "Write a Python function reverse_string(s: str) -> str that reverses "
     "a string. Output only the code, no explanation."),
    ("java-tamil",
     "Java-ல் inheritance என்றால் என்ன? ஒரு வாக்கியத்தில் "
     "விளக்கவும்."),
    ("react-component",
     "Write a minimal React functional component named Counter that shows a "
     "number and an increment button. Output only the code."),
    ("jvm-jre-jdk",
     "Explain the difference between JVM, JRE, and JDK in 3 sentences."),
]


def ask(prompt):
    payload = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }).encode()
    req = urllib.request.Request(
        f"{BASE}/chat/completions", data=payload,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {KEY}"},
        method="POST")
    start = time.time()
    with urllib.request.urlopen(req, timeout=180) as resp:
        body = json.loads(resp.read().decode("utf-8", "replace"))
    elapsed = time.time() - start
    content = body["choices"][0]["message"]["content"]
    return content, elapsed


def main():
    failures = 0
    bad_markers = ("hard time", "encountering an error", "encountered an error",
                   "try something else", "try again", "cannot help",
                   "can not help", "unable to")
    for name, prompt in PROMPTS:
        content, elapsed = "", 0.0
        for attempt in range(1, 4):
            try:
                content, elapsed = ask(prompt)
            except Exception as exc:
                print(f"{name}: ERROR {type(exc).__name__}: {exc}")
                content = ""
            low = content.lower()
            if content.strip() and not any(m in low for m in bad_markers):
                break
            time.sleep(2)
        preview = content.strip().replace("\n", " ")[:220]
        print(f"{name}: OK {elapsed:.1f}s len={len(content)} :: {preview}")
        if not content.strip() or any(m in content.lower() for m in bad_markers):
            print("  !! no substantive answer after 3 attempts")
            failures += 1
    print(f"FAILURES={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
