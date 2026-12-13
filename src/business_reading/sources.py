"""Keep source locations stable across review rounds."""
from pathlib import Path


def records_from(paths: list[Path]) -> dict:
    records = {}
    for path in paths:
        if path.suffix.lower() not in {".md", ".txt"}:
            raise ValueError(f"请使用 UTF-8 的 .txt 或 .md 单据文件：{path}")
        for line, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if raw.strip():
                records[f"R{len(records) + 1}"] = {
                    "file": str(path), "line": line, "text": raw.strip()}
    if not records:
        raise ValueError("材料为空，至少需要一行记录。")
    return records
