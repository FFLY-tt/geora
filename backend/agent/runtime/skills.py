"""
Skills: the professional know how of the digital employee, kept as text in git.

A skill is a folder `agent/skills/<name>/` with a `SKILL.md` and optional template files. The file starts with a
header between two lines of `---` that holds `name`, `description` and, optionally, `templates` (file names in the
same folder, separated by commas). The owner can improve a skill by editing the text, with no change in code.

Loading is in two parts. `catalog()` reads only the headers: the name and the description of every skill, which is
what a step needs to know which skill fits. `load()` reads the whole `SKILL.md` and the templates it names, only
for a skill that a step really uses, and returns a hash of everything it read. The step records that hash, so it is
known afterwards which version of the text was used.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent / "skills"
SKILL_FILE = "SKILL.md"
_FENCE = "---"


class SkillError(Exception):
    """A skill is missing or its file is not written as expected."""


@dataclass(frozen=True)
class SkillInfo:
    name: str
    description: str


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    templates: dict[str, str]
    content_hash: str


def _parse_header(lines: list[str], where: str) -> dict[str, str]:
    """The `key: value` lines between the two fences. `lines` starts with the first fence."""
    if not lines or lines[0].strip() != _FENCE:
        raise SkillError(f"{where} must start with a header between two lines of ---")
    header: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == _FENCE:
            return header
        if ":" in line:
            key, _, value = line.partition(":")
            header[key.strip().lower()] = value.strip()
    raise SkillError(f"{where} has a header that is never closed")


def _read_header(path: Path) -> dict[str, str]:
    """Read the file only up to the end of its header."""
    lines: list[str] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            lines.append(line)
            if len(lines) > 1 and line.strip() == _FENCE:
                break
    return _parse_header(lines, str(path))


def _read_full(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class SkillLibrary:
    def __init__(self, root: Path | None = None):
        self.root = root or SKILL_ROOT

    def catalog(self) -> list[SkillInfo]:
        """The name and description of every skill. Reads the headers only, never a body or a template."""
        found = []
        for folder in sorted(p for p in self.root.iterdir() if p.is_dir()) if self.root.is_dir() else []:
            path = folder / SKILL_FILE
            if not path.is_file():
                continue
            header = _read_header(path)
            if header.get("name") != folder.name or not header.get("description"):
                raise SkillError(f"{path} needs a name equal to its folder name and a description")
            found.append(SkillInfo(header["name"], header["description"]))
        return found

    def load(self, name: str) -> Skill:
        """The whole text of one skill and its templates, with the hash of all of it."""
        if not name or "/" in name or "\\" in name or name.startswith("."):
            raise SkillError(f"{name!r} is not a skill name")
        folder = self.root / name
        path = folder / SKILL_FILE
        if not path.is_file():
            raise SkillError(f"There is no skill called {name}")
        text = _read_full(path)
        lines = text.splitlines(keepends=True)
        header = _parse_header(lines, str(path))
        if header.get("name") != name or not header.get("description"):
            raise SkillError(f"{path} needs a name equal to its folder name and a description")
        end = next(i for i, line in enumerate(lines[1:], start=1) if line.strip() == _FENCE)
        body = "".join(lines[end + 1:]).lstrip("\n")

        templates: dict[str, str] = {}
        for file_name in [t.strip() for t in header.get("templates", "").split(",") if t.strip()]:
            target = (folder / file_name).resolve()
            if folder.resolve() not in target.parents or not target.is_file():
                raise SkillError(f"Skill {name} names a template that is not in its folder: {file_name}")
            templates[file_name] = _read_full(target)

        digest = hashlib.sha256(text.encode("utf-8"))
        for file_name in sorted(templates):
            digest.update(b"\0" + file_name.encode("utf-8") + b"\0" + templates[file_name].encode("utf-8"))
        return Skill(name, header["description"], body, templates, digest.hexdigest())
