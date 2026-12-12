"""Accuracy-test history as JSONL."""
import json
from pathlib import Path


def append(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def averages(path: Path) -> dict[str, dict]:
    sums: dict[str, list] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, UnicodeDecodeError):
        return {}
    for line in lines:
        try:
            r = json.loads(line)
            model, wer, secs = r["model"], float(r["wer"]), float(r["seconds"])
            if not isinstance(model, str):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            continue
        s = sums.setdefault(model, [0, 0.0, 0.0])
        s[0] += 1
        s[1] += wer
        s[2] += secs
    return {m: {"runs": n, "wer": w / n, "seconds": t / n} for m, (n, w, t) in sums.items()}
