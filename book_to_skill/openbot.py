"""Build the OpenBot pack that ships a generated skill to OpenBot.

A pack lives in `<skill_dir>/openbot-pack/` and holds four things:

* `skill-bundle.zip`: the skill files (SKILL.md, glossary, patterns, cheatsheet,
  chapters) that the bot reads as grounding material.
* `bot-instructions.md`: concise operating instructions (at most 4800 chars)
  explaining how the bot reads `/home/azril/work/book-skills/<slug>/` locally
  and uses `eq13-books` MCP tools only as fallback.
* `bot-config.json`: machine readable pack metadata recommending the eq13
  ag-ui runtime (`eq13-books-reader`, `gemini-4-hydrogen-high`, fallback
  `MiniMax-M4`) and `eq13-books` MCP compatibility.
* `openbot-skill.md`: OpenBot skill entrypoint and file index.

`validate_skill_bundle()` is the gate. It rejects packs that miss SKILL.md,
miss required OpenBot pack files, exceed 4800 characters in
`bot-instructions.md`, contain an em dash or en dash in any markdown file, or
carry a broken or incomplete zip. `build_openbot_pack()` writes the pack and
then runs that gate, so a returned pack has always passed validation.
"""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from book_to_skill.exceptions import ExtractionError

EM_DASH = "\u2014"
EN_DASH = "\u2013"

#: Maximum character budget for OpenBot `bot-instructions.md`.
BOT_INSTRUCTIONS_MAX_CHARS = 4800

#: Recommended runtime engine, AG-UI endpoint, agent, model, and MCP server recorded in `bot-config.json`.
RECOMMENDED_ENGINE = "ag-ui"
RECOMMENDED_AGUI_URL = "http://100.126.203.69:4215/ag-ui/books"
RECOMMENDED_AGENT = "eq13-books-reader"
RECOMMENDED_MODEL = "gemini-4-hydrogen-high"
FALLBACK_MODEL = "MiniMax-M4"
RECOMMENDED_MCP = "eq13-books"

#: Skill files that always sit at the top of a bundle, in this order.
BUNDLE_FILES = ("SKILL.md", "glossary.md", "patterns.md", "cheatsheet.md")

#: Tools the bot is expected to use via eq13-books, recorded in bot-config.json.
MCP_TOOLS = [
    "eq13_book_list",
    "eq13_book_search",
    "eq13_book_outline",
    "eq13_book_read",
]

_FRONT_MATTER_FENCE = "---"
_H1_RE = re.compile(r"^#\s+(.+?)\s*#*\s*$", re.MULTILINE)


def _parse_frontmatter(text: str) -> dict[str, str]:
    """Return the flat key/value pairs of a YAML frontmatter block.

    Only top level scalars are read. Nested mappings, lists and multiline
    values are skipped, because a bundle needs flat metadata such as `name`
    and `description` and nothing more. PyYAML is not a dependency, so the
    block is parsed by hand.
    """
    if not text:
        return {}

    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != _FRONT_MATTER_FENCE:
        return {}

    body: list[str] = []
    for line in lines[1:]:
        if line.strip() in (_FRONT_MATTER_FENCE, "..."):
            break
        body.append(line)
    else:
        # No closing fence, so this is not a frontmatter block.
        return {}

    fields: dict[str, str] = {}
    for line in body:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line[:1] in (" ", "\t"):
            # Nested or continuation line, not a flat key.
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            fields[key] = value
    return fields


def _first_h1(text: str) -> str:
    """Return the first H1 heading of a markdown document, or an empty string."""
    match = _H1_RE.search(text)
    if not match:
        return ""
    return match.group(1).strip()


def _dash_violations(text: str) -> list[tuple[int, str]]:
    """Return (line number, label) for every em dash or en dash in a text."""
    found: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if EM_DASH in line:
            found.append((lineno, "em dash (U+2014)"))
        if EN_DASH in line:
            found.append((lineno, "en dash (U+2013)"))
    return found


def _markdown_files(skill_dir: Path) -> list[Path]:
    """Return every markdown file of the skill that the dash rule applies to."""
    candidates: list[Path] = [skill_dir / name for name in BUNDLE_FILES]

    chapters_dir = skill_dir / "chapters"
    if chapters_dir.is_dir():
        candidates.extend(sorted(chapters_dir.glob("*.md")))

    pack_dir = skill_dir / "openbot-pack"
    candidates.append(pack_dir / "bot-instructions.md")
    candidates.append(pack_dir / "openbot-skill.md")
    return [path for path in candidates if path.is_file()]


def validate_skill_bundle(skill_dir: Path) -> list[str]:
    """Check a skill directory and return a list of errors.

    An empty list means the skill is a valid OpenBot bundle.
    """
    skill_dir = Path(skill_dir)
    pack_dir = skill_dir / "openbot-pack"
    errors: list[str] = []

    if not (skill_dir / "SKILL.md").is_file():
        errors.append(f"Missing SKILL.md in {skill_dir}")

    for path in _markdown_files(skill_dir):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"Cannot read {path}: {exc}")
            continue
        try:
            rel = path.relative_to(skill_dir).as_posix()
        except ValueError:
            rel = path.as_posix()
        for lineno, label in _dash_violations(text):
            errors.append(f"{rel}:{lineno}: {label} is not allowed")

    instructions_path = pack_dir / "bot-instructions.md"
    if not instructions_path.is_file():
        errors.append(f"Missing bot-instructions.md in {pack_dir}")
    else:
        try:
            instructions_text = instructions_path.read_text(encoding="utf-8")
            if len(instructions_text) > BOT_INSTRUCTIONS_MAX_CHARS:
                errors.append(
                    f"openbot-pack/bot-instructions.md exceeds {BOT_INSTRUCTIONS_MAX_CHARS} "
                    f"characters ({len(instructions_text)})"
                )
        except OSError as exc:
            errors.append(f"Cannot read {instructions_path}: {exc}")

    openbot_skill_path = pack_dir / "openbot-skill.md"
    if not openbot_skill_path.is_file():
        errors.append(f"Missing openbot-skill.md in {pack_dir}")
    else:
        try:
            if not openbot_skill_path.read_text(encoding="utf-8").strip():
                errors.append("openbot-pack/openbot-skill.md is empty")
        except OSError as exc:
            errors.append(f"Cannot read {openbot_skill_path}: {exc}")

    config_path = pack_dir / "bot-config.json"
    if not config_path.is_file():
        errors.append(f"Missing bot-config.json in {pack_dir}")
    else:
        try:
            parsed_config = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(parsed_config, dict):
                errors.append("openbot-pack/bot-config.json must be a JSON object")
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Invalid bot-config.json: {exc}")

    bundle = pack_dir / "skill-bundle.zip"
    if not bundle.is_file():
        errors.append(f"Missing skill bundle {bundle}")
    else:
        try:
            with zipfile.ZipFile(bundle) as archive:
                broken = archive.testzip()
                if broken is not None:
                    errors.append(f"Corrupt entry in skill bundle: {broken}")
                if "SKILL.md" not in set(archive.namelist()):
                    errors.append("Skill bundle does not contain SKILL.md")
        except (zipfile.BadZipFile, OSError) as exc:
            errors.append(f"Skill bundle is not a readable zip file: {exc}")

    return errors


def _bundle_files(skill_dir: Path) -> list[str]:
    """Return the relative paths of the files that go into the bundle."""
    relatives = [name for name in BUNDLE_FILES if (skill_dir / name).is_file()]

    chapters_dir = skill_dir / "chapters"
    if chapters_dir.is_dir():
        relatives.extend(
            f"chapters/{path.name}" for path in sorted(chapters_dir.glob("*.md"))
        )
    return relatives


def _default_bot_instructions(slug: str, title: str) -> str:
    """Return the default OpenBot instructions written when none exist yet."""
    skill_root = f"/home/azril/work/book-skills/{slug}/"
    return f"""# OpenBot instructions

You are the OpenBot assistant for "{title}".

## Primary local workflow (read-only)

1. Work read-only inside `{skill_root}` using `grep_search` and `view_file` only. Never modify files or browse outside `{skill_root}`.
2. Start by checking `SKILL.md` (or `glossary.md`, `patterns.md`, `cheatsheet.md`) or searching `{skill_root}` with `grep_search` for 2 to 4 keywords to locate the relevant chapter.
3. Read ONLY the targeted line range or section with `view_file` instead of loading full unrelated chapters.
4. Tool budget: aim for 1 to 3 tool calls, and NEVER exceed 4 tool calls total per message.
5. Fast exit for missing or lightly mentioned topics: if `grep_search` finds zero matches or only passing mentions, briefly report any passing mentions with their plain relative paths and state clearly in 2 to 3 sentences that the book has no dedicated protocol or section on this topic, then stop immediately.

## Grounding and citation rules

1. Answer from the book skill files inside `{skill_root}` (`SKILL.md`, `glossary.md`, `patterns.md`, `cheatsheet.md`, `chapters/*.md`, and `openbot-skill.md` / `skill-bundle.zip`). If your own memory disagrees, the book skill files win, and you state that clearly.
2. Cite plain relative paths such as `chapters/<file>.md` (and exact headings) for every claim, without `file:///` links.
3. Keep answers concise, direct, and grounded, and NEVER use em-dashes or en-dashes.

## Fallback MCP context ({RECOMMENDED_MCP})

If invoked via the `{RECOMMENDED_MCP}` MCP server instead of local `{skill_root}` reads, use `eq13_book_search(slug="{slug}", query="<2-4 keywords>")` first and `eq13_book_read(slug="{slug}", relative_path="...", heading="...", max_chars=12000)` (never > 14000) within the same 4 tool calls cap and fast-exit rule.

## Bundle contents

* `openbot-skill.md`: OpenBot entrypoint and chapter map.
* `SKILL.md`: routes a question to the right chapter.
* `glossary.md`: the terms the book uses.
* `patterns.md`: the structures and techniques the book repeats.
* `cheatsheet.md`: quick reference for common tasks.

Do not answer before checking `{skill_root}` via `grep_search` or `view_file` (or `{RECOMMENDED_MCP}` fallback).
"""


def _default_openbot_skill(
    slug: str,
    title: str,
    description: str,
    files_packed: list[str],
) -> str:
    """Return the default OpenBot skill entrypoint markdown."""
    desc = description or f"OpenBot skill pack for {title}"
    chapters = [rel for rel in files_packed if rel.startswith("chapters/")]
    top_files = [rel for rel in files_packed if not rel.startswith("chapters/")]

    tools_list = ", ".join(f"`{tool}`" for tool in MCP_TOOLS)
    lines = [
        "---",
        f"name: {slug}",
        f"description: {desc}",
        "target: openbot",
        f"recommended_engine: {RECOMMENDED_ENGINE}",
        f"agui_endpoint: {RECOMMENDED_AGUI_URL}",
        f"recommended_agent: {RECOMMENDED_AGENT}",
        f"recommended_model: {RECOMMENDED_MODEL}",
        f"fallback_model: {FALLBACK_MODEL}",
        f"recommended_mcp: {RECOMMENDED_MCP}",
        "---",
        "",
        f"# {title}",
        "",
        desc,
        "",
        "## Runtime target",
        "",
        f"* Engine: `{RECOMMENDED_ENGINE}`",
        f"* AG-UI endpoint: `{RECOMMENDED_AGUI_URL}`",
        f"* Agent: `{RECOMMENDED_AGENT}`",
        f"* Model: `{RECOMMENDED_MODEL}` (fallback: `{FALLBACK_MODEL}`)",
        f"* MCP server: `{RECOMMENDED_MCP}` ({tools_list})",
        f"* Workflow: local read-only reads in `/home/azril/work/book-skills/{slug}/` (`grep_search`, `view_file`), with search-first `{RECOMMENDED_MCP}` MCP fallback (`eq13_book_search`, `eq13_book_read`)",
        "* Instructions: `bot-instructions.md` (max 4800 chars)",
        "* Config: `bot-config.json`",
        "* Bundle archive: `skill-bundle.zip`",
        "",
        "## Packed skill files",
        "",
    ]
    for rel in top_files:
        lines.append(f"* `{rel}`")
    if chapters:
        lines.append("")
        lines.append("## Chapters")
        lines.append("")
        for rel in chapters:
            lines.append(f"* `{rel}`")
    lines.append("")
    return "\n".join(lines)


def build_openbot_pack(
    skill_dir: Path,
    *,
    slug: str | None = None,
    title: str | None = None,
) -> dict:
    """Build the OpenBot pack of a skill directory and return its paths.

    The bundle zip is always rewritten. `bot-instructions.md`, `bot-config.json`,
    and `openbot-skill.md` are written only when missing, so hand written files
    survive rebuilds. The pack is validated before it is returned, and a pack
    that fails validation raises `ExtractionError`.
    """
    skill_dir = Path(skill_dir)

    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        raise ExtractionError(f"Missing SKILL.md in {skill_dir}")

    text = skill_md.read_text(encoding="utf-8")
    frontmatter = _parse_frontmatter(text)

    book_slug = slug or frontmatter.get("name") or skill_dir.name
    book_title = title or _first_h1(text) or book_slug
    description = frontmatter.get("description", "")

    pack_dir = skill_dir / "openbot-pack"
    pack_dir.mkdir(parents=True, exist_ok=True)

    files_packed = _bundle_files(skill_dir)

    bundle_path = pack_dir / "skill-bundle.zip"
    with zipfile.ZipFile(bundle_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel in files_packed:
            source = skill_dir / rel
            archive.write(source, arcname=rel)

    instructions_path = pack_dir / "bot-instructions.md"
    if not instructions_path.is_file():
        instructions_path.write_text(
            _default_bot_instructions(book_slug, book_title), encoding="utf-8"
        )

    openbot_skill_path = pack_dir / "openbot-skill.md"
    if not openbot_skill_path.is_file():
        openbot_skill_path.write_text(
            _default_openbot_skill(book_slug, book_title, description, files_packed),
            encoding="utf-8",
        )

    config_path = pack_dir / "bot-config.json"
    if not config_path.is_file():
        config = {
            "target": "openbot",
            "slug": book_slug,
            "title": book_title,
            "description": description,
            "recommended_engine": RECOMMENDED_ENGINE,
            "agui_endpoint": RECOMMENDED_AGUI_URL,
            "recommended_agent": RECOMMENDED_AGENT,
            "recommended_model": RECOMMENDED_MODEL,
            "fallback_model": FALLBACK_MODEL,
            "recommended_mcp": RECOMMENDED_MCP,
            "mcp_servers": [RECOMMENDED_MCP],
            "mcp_tools": list(MCP_TOOLS),
            "openbot_skill": "openbot-skill.md",
            "bot_instructions": "bot-instructions.md",
            "max_instructions_chars": BOT_INSTRUCTIONS_MAX_CHARS,
            "skill_bundle": "skill-bundle.zip",
            "chapters": [
                rel for rel in files_packed if rel.startswith("chapters/")
            ],
        }
        config_path.write_text(
            json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    errors = validate_skill_bundle(skill_dir)
    if errors:
        raise ExtractionError("OpenBot bundle validation failed: " + "; ".join(errors))

    return {
        "slug": book_slug,
        "title": book_title,
        "pack_dir": str(pack_dir),
        "bundle_path": str(bundle_path),
        "bot_instructions": str(instructions_path),
        "bot_config": str(config_path),
        "openbot_skill": str(openbot_skill_path),
        "files_packed": files_packed,
    }
