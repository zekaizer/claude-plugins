"""Vault access: direct files, or a vault agent driven by the user's guide."""
import os
from codecs import BOM_UTF16_BE, BOM_UTF16_LE
from pathlib import Path

from .agent import AgentError

_LIST = {"type": "object", "required": ["paths"], "properties": {"paths": {"type": "array", "items": {"type": "string"}}}}
_READ = {
    "type": "object", "required": ["notes"],
    "properties": {"notes": {"type": "array", "items": {
        "type": "object", "required": ["path", "content"],
        "properties": {"path": {"type": "string"}, "content": {"type": "string"}}}}},
}
_WRITE = {"type": "object", "required": ["content_after"], "properties": {"content_after": {"type": "string"}}}


class VaultError(Exception):
    pass


class DirVault:
    """Paths are POSIX, relative to the tracker directory. A read leaves out a note that is gone or cannot be read."""

    def __init__(self, root):
        self.root = Path(root)

    def list(self):
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*.md") if not os.path.isdir(p))

    def read(self, paths):
        notes = {}
        for p in paths:
            try:
                notes[p] = (self.root / p).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                pass
        return notes

    def read_garbled(self, path):
        """What can be made out of a note in another encoding: property names, ids and most threads. "" when it cannot be opened."""
        try:
            data = (self.root / path).read_bytes()
        except OSError:
            return ""
        return data.decode("utf-16" if data[:2] in (BOM_UTF16_LE, BOM_UTF16_BE) else "utf-8", "replace")

    def write(self, path, text):
        target = self.root / path
        tmp = target.with_name(target.name + ".tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, target)
        except OSError as e:
            raise VaultError(f"vault write: {path}: {e.strerror}") from e

    def move(self, old, new):
        """Rename a note. Returns False when there is one at the new path or the disk refuses."""
        target = self.root / new
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                return False
            os.rename(self.root / old, target)
        except OSError:
            return False
        return True


class AgentVault:
    """Same contract through an agent that holds only vault tools and never sees provider messages."""

    def __init__(self, claude, cfg, guide_text):
        self.claude, self.tools = claude, cfg["vault"]["tools"]
        self.base = {"tracker_dir": cfg["vault"]["tracker_dir"], "guide": guide_text}

    def _call(self, op, schema, **args):
        try:
            return self.claude.call("vault", {**self.base, "op": op, **args}, schema, self.tools)
        except AgentError as e:
            raise VaultError(f"vault {op}: {e}") from e

    def list(self):
        return sorted(p for p in self._call("list", _LIST)["paths"] if p.endswith(".md"))

    def read(self, paths):
        if not paths:
            return {}
        notes = self._call("read", _READ, paths=list(paths))["notes"]
        return {n["path"]: n["content"] for n in notes if n["path"] in paths}

    def read_garbled(self, path):
        return ""

    def move(self, old, new):
        """The vault agent has no operation for it."""
        return False

    def write(self, path, text):
        after = self._call("write", _WRITE, path=path, content=text)["content_after"]
        if after.strip() != text.strip():
            raise VaultError(f"vault write: {path} differs from what was sent")
