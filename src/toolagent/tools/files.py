"""File tools confined to a workspace directory.

Every path is resolved (following symlinks) and must stay inside the workspace,
so ``../`` tricks, absolute paths and symlinks pointing outside are refused.
"""

from __future__ import annotations

from pathlib import Path

from toolagent.tools.base import ToolError

MAX_READ_CHARS = 20_000
MAX_WRITE_CHARS = 100_000
MAX_LISTED = 200


class Workspace:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise ValueError(f"workspace {self.root} is not a directory")

    def resolve(self, relative: str) -> Path:
        candidate = (self.root / relative).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ToolError(f"access denied: {relative!r} is outside the workspace")
        return candidate

    def list_files(self, directory: str) -> str:
        path = self.resolve(directory)
        if not path.is_dir():
            raise ToolError(f"not a directory: {directory}")
        entries = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name))
        lines = [
            f"{p.name}/" if p.is_dir() else f"{p.name}  ({p.stat().st_size} bytes)"
            for p in entries[:MAX_LISTED]
        ]
        if len(entries) > MAX_LISTED:
            lines.append(f"... {len(entries) - MAX_LISTED} more")
        return "\n".join(lines) or "(empty directory)"

    def read_file(self, path: str) -> str:
        target = self.resolve(path)
        if not target.is_file():
            raise ToolError(f"file not found: {path}")
        text = target.read_text(encoding="utf-8", errors="replace")
        if len(text) > MAX_READ_CHARS:
            return text[:MAX_READ_CHARS] + f"\n[... truncated, {len(text)} characters in total]"
        return text

    def write_file(self, path: str, content: str) -> str:
        if len(content) > MAX_WRITE_CHARS:
            raise ToolError(f"content larger than {MAX_WRITE_CHARS} characters")
        target = self.resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"wrote {len(content)} characters to {target.relative_to(self.root).as_posix()}"
