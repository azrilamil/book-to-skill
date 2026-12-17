"""Unit tests for the OpenBot pack builder.

The pack is the shipping format of a generated skill for OpenBot, so the
tests cover the happy path (bundle zip, bot instructions within the 4800 char
limit, bot config recommending the eq13 ag-ui runtime with eq13-books MCP
compatibility, and openbot-skill.md), preserving hand written pack files on
rebuild, rejecting missing SKILL.md or missing pack artifacts, enforcing the
4800 char limit on bot-instructions.md, and keeping em dashes and en dashes out
of every markdown file of the bundle.
"""

import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from book_to_skill import openbot as openbot_module  # noqa: E402
from book_to_skill.exceptions import ExtractionError  # noqa: E402
from book_to_skill.openbot import (  # noqa: E402
    BOT_INSTRUCTIONS_MAX_CHARS,
    build_openbot_pack,
    validate_skill_bundle,
)

EM_DASH = "\u2014"
EN_DASH = "\u2013"


def test_openbot_module_constants():
    """Module constants expose eq13 AG-UI primary and eq13-books MCP fallback settings."""
    assert openbot_module.RECOMMENDED_ENGINE == "ag-ui"
    assert openbot_module.RECOMMENDED_AGUI_URL == "http://100.126.203.69:4215/ag-ui/books"
    assert openbot_module.RECOMMENDED_AGENT == "eq13-books-reader"
    assert openbot_module.RECOMMENDED_MODEL == "gemini-4-hydrogen-high"
    assert openbot_module.FALLBACK_MODEL == "MiniMax-M4"
    assert openbot_module.RECOMMENDED_MCP == "eq13-books"
    assert openbot_module.MCP_TOOLS == [
        "eq13_book_list",
        "eq13_book_search",
        "eq13_book_outline",
        "eq13_book_read",
    ]


def _write_skill(directory: Path, name: str = "clean-skill") -> Path:
    """Create a minimal but valid skill directory and return it."""
    skill_dir = directory / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: clean-skill\n"
        "description: A clean skill used by the tests\n"
        "---\n"
        "\n"
        "# Clean skill\n"
        "\n"
        "Router content without any dash.\n",
        encoding="utf-8",
    )
    (skill_dir / "glossary.md").write_text("# Glossary\n\nA term.\n", encoding="utf-8")
    (skill_dir / "patterns.md").write_text("# Patterns\n\nA pattern.\n", encoding="utf-8")
    (skill_dir / "cheatsheet.md").write_text("# Cheatsheet\n\nA row.\n", encoding="utf-8")
    chapters = skill_dir / "chapters"
    chapters.mkdir(exist_ok=True)
    (chapters / "01-intro.md").write_text("# Intro\n\nChapter one.\n", encoding="utf-8")
    (chapters / "02-core.md").write_text("# Core\n\nChapter two.\n", encoding="utf-8")
    return skill_dir


def test_build_writes_bundle_instructions_config_and_skill(tmp_path):
    """A clean skill turns into a complete OpenBot pack."""
    skill_dir = _write_skill(tmp_path)

    result = build_openbot_pack(skill_dir)

    assert result["slug"] == "clean-skill"
    assert result["title"] == "Clean skill"

    pack_dir = skill_dir / "openbot-pack"
    assert Path(result["pack_dir"]) == pack_dir

    bundle_path = Path(result["bundle_path"])
    assert bundle_path == pack_dir / "skill-bundle.zip"
    assert bundle_path.is_file()

    with zipfile.ZipFile(bundle_path) as archive:
        names = set(archive.namelist())
    assert names == {
        "SKILL.md",
        "glossary.md",
        "patterns.md",
        "cheatsheet.md",
        "chapters/01-intro.md",
        "chapters/02-core.md",
    }
    assert result["files_packed"] == [
        "SKILL.md",
        "glossary.md",
        "patterns.md",
        "cheatsheet.md",
        "chapters/01-intro.md",
        "chapters/02-core.md",
    ]

    instructions_path = Path(result["bot_instructions"])
    assert instructions_path == pack_dir / "bot-instructions.md"
    instructions = instructions_path.read_text(encoding="utf-8")
    assert instructions_path.is_file()
    assert len(instructions) <= BOT_INSTRUCTIONS_MAX_CHARS
    assert BOT_INSTRUCTIONS_MAX_CHARS == 4800
    assert "/home/azril/work/book-skills/clean-skill/" in instructions
    assert "grep_search" in instructions
    assert "view_file" in instructions
    assert "eq13-books" in instructions
    assert 'eq13_book_search(slug="clean-skill"' in instructions
    assert 'eq13_book_read(slug="clean-skill"' in instructions
    assert "max_chars=12000" in instructions
    assert "14000" in instructions
    assert "4 tool calls" in instructions
    assert "2 to 3 sentences" in instructions.lower()
    assert "no dedicated protocol" in instructions.lower()
    assert "chapters/<file>.md" in instructions
    assert "without `file:///`" in instructions.lower()
    assert "skill-bundle.zip" in instructions
    assert "openbot-skill.md" in instructions
    assert EM_DASH not in instructions
    assert EN_DASH not in instructions
    assert validate_skill_bundle(skill_dir) == []

    openbot_skill_path = Path(result["openbot_skill"])
    assert openbot_skill_path == pack_dir / "openbot-skill.md"
    openbot_skill = openbot_skill_path.read_text(encoding="utf-8")
    assert openbot_skill_path.is_file()
    assert "clean-skill" in openbot_skill
    assert "recommended_engine: ag-ui" in openbot_skill
    assert "agui_endpoint: http://100.126.203.69:4215/ag-ui/books" in openbot_skill
    assert "recommended_agent: eq13-books-reader" in openbot_skill
    assert "recommended_model: gemini-4-hydrogen-high" in openbot_skill
    assert "fallback_model: MiniMax-M4" in openbot_skill
    assert "recommended_mcp: eq13-books" in openbot_skill
    for tool in (
        "eq13_book_list",
        "eq13_book_search",
        "eq13_book_outline",
        "eq13_book_read",
    ):
        assert tool in openbot_skill
    assert "skill-bundle.zip" in openbot_skill
    assert EM_DASH not in openbot_skill
    assert EN_DASH not in openbot_skill

    config_path = Path(result["bot_config"])
    assert config_path == pack_dir / "bot-config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    assert config["target"] == "openbot"
    assert config["slug"] == "clean-skill"
    assert config["title"] == "Clean skill"
    assert config["description"] == "A clean skill used by the tests"
    assert config["recommended_engine"] == "ag-ui"
    assert config["agui_endpoint"] == "http://100.126.203.69:4215/ag-ui/books"
    assert config["recommended_agent"] == "eq13-books-reader"
    assert config["recommended_model"] == "gemini-4-hydrogen-high"
    assert config["fallback_model"] == "MiniMax-M4"
    assert config["recommended_mcp"] == "eq13-books"
    assert "eq13-books" in config["mcp_servers"]
    assert config["mcp_tools"] == [
        "eq13_book_list",
        "eq13_book_search",
        "eq13_book_outline",
        "eq13_book_read",
    ]
    assert config["openbot_skill"] == "openbot-skill.md"
    assert config["bot_instructions"] == "bot-instructions.md"
    assert config["max_instructions_chars"] == 4800
    assert config["skill_bundle"] == "skill-bundle.zip"
    assert config["chapters"] == ["chapters/01-intro.md", "chapters/02-core.md"]


def test_build_writes_agui_bot_config(tmp_path):
    """Default bot-config.json includes eq13 AG-UI primary and MCP fallback fields."""
    skill_dir = _write_skill(tmp_path)

    result = build_openbot_pack(skill_dir)
    config = json.loads(Path(result["bot_config"]).read_text(encoding="utf-8"))

    assert config == {
        "target": "openbot",
        "slug": "clean-skill",
        "title": "Clean skill",
        "description": "A clean skill used by the tests",
        "recommended_engine": "ag-ui",
        "agui_endpoint": "http://100.126.203.69:4215/ag-ui/books",
        "recommended_agent": "eq13-books-reader",
        "recommended_model": "gemini-4-hydrogen-high",
        "fallback_model": "MiniMax-M4",
        "recommended_mcp": "eq13-books",
        "mcp_servers": ["eq13-books"],
        "mcp_tools": [
            "eq13_book_list",
            "eq13_book_search",
            "eq13_book_outline",
            "eq13_book_read",
        ],
        "openbot_skill": "openbot-skill.md",
        "bot_instructions": "bot-instructions.md",
        "max_instructions_chars": 4800,
        "skill_bundle": "skill-bundle.zip",
        "chapters": ["chapters/01-intro.md", "chapters/02-core.md"],
    }


def test_build_writes_agui_openbot_skill(tmp_path):
    """Default openbot-skill.md includes AG-UI fields in frontmatter and Runtime target."""
    skill_dir = _write_skill(tmp_path)

    result = build_openbot_pack(skill_dir)
    content = Path(result["openbot_skill"]).read_text(encoding="utf-8")

    frontmatter_block, _, body = content.partition("\n---\n")
    for expected_fm in (
        "name: clean-skill",
        "target: openbot",
        "recommended_engine: ag-ui",
        "agui_endpoint: http://100.126.203.69:4215/ag-ui/books",
        "recommended_agent: eq13-books-reader",
        "recommended_model: gemini-4-hydrogen-high",
        "fallback_model: MiniMax-M4",
        "recommended_mcp: eq13-books",
    ):
        assert expected_fm in frontmatter_block

    assert "## Runtime target" in body
    runtime_section = body.split("## Runtime target", 1)[1].split("## Packed skill files", 1)[0]
    for expected_rt in (
        "ag-ui",
        "http://100.126.203.69:4215/ag-ui/books",
        "eq13-books-reader",
        "gemini-4-hydrogen-high",
        "MiniMax-M4",
        "eq13-books",
        "eq13_book_list",
        "eq13_book_search",
        "eq13_book_outline",
        "eq13_book_read",
    ):
        assert expected_rt in runtime_section

    assert EM_DASH not in content
    assert EN_DASH not in content


def test_build_writes_agui_bot_instructions(tmp_path):
    """Default bot-instructions.md targets local /home/azril/work/book-skills/<slug>/ with MCP fallback."""
    skill_dir = _write_skill(tmp_path)

    result = build_openbot_pack(skill_dir)
    instructions = Path(result["bot_instructions"]).read_text(encoding="utf-8")

    assert len(instructions) <= BOT_INSTRUCTIONS_MAX_CHARS
    assert "/home/azril/work/book-skills/clean-skill/" in instructions
    assert "read-only" in instructions.lower()
    assert "grep_search" in instructions
    assert "view_file" in instructions
    assert "4 tool calls" in instructions
    assert "chapters/<file>.md" in instructions
    assert "file:///" in instructions
    assert "without" in instructions.lower() and "file:///" in instructions
    assert "2 to 3 sentences" in instructions.lower()
    assert "no dedicated protocol" in instructions.lower()
    assert "fallback" in instructions.lower()
    assert "eq13-books" in instructions
    assert "eq13_book_search" in instructions
    assert "eq13_book_read" in instructions
    assert "max_chars=12000" in instructions
    assert EM_DASH not in instructions
    assert EN_DASH not in instructions


def test_build_keeps_hand_written_openbot_files(tmp_path):
    """Custom bot instructions, config, and openbot-skill.md survive a rebuild."""
    skill_dir = _write_skill(tmp_path)
    pack_dir = skill_dir / "openbot-pack"
    pack_dir.mkdir(exist_ok=True)
    custom_instructions = "# Custom instructions\n\nHand written by the operator.\n"
    custom_skill = "---\nname: clean-skill\ndescription: Custom\n---\n\n# Custom OpenBot Skill\n"
    custom_config = json.dumps({"slug": "clean-skill", "recommended_model": "MiniMax-M4"}) + "\n"
    (pack_dir / "bot-instructions.md").write_text(custom_instructions, encoding="utf-8")
    (pack_dir / "openbot-skill.md").write_text(custom_skill, encoding="utf-8")
    (pack_dir / "bot-config.json").write_text(custom_config, encoding="utf-8")

    result = build_openbot_pack(skill_dir)

    assert Path(result["bot_instructions"]).read_text(encoding="utf-8") == custom_instructions
    assert Path(result["openbot_skill"]).read_text(encoding="utf-8") == custom_skill
    assert Path(result["bot_config"]).read_text(encoding="utf-8") == custom_config


def test_missing_skill_md_raises(tmp_path):
    """A directory without SKILL.md cannot be packed."""
    empty = tmp_path / "empty-skill"
    empty.mkdir()

    with pytest.raises(ExtractionError, match="Missing SKILL.md"):
        build_openbot_pack(empty)


def test_em_dash_in_skill_md_is_rejected(tmp_path):
    """An em dash anywhere in the skill files fails the validation."""
    skill_dir = _write_skill(tmp_path)
    (skill_dir / "SKILL.md").write_text(
        "# Clean skill\n\nRouter content " + EM_DASH + " with a dash.\n",
        encoding="utf-8",
    )

    with pytest.raises(ExtractionError, match="OpenBot bundle validation failed"):
        build_openbot_pack(skill_dir)

    errors = validate_skill_bundle(skill_dir)
    assert any("SKILL.md" in error for error in errors)


def test_en_dash_in_chapter_is_rejected(tmp_path):
    """An en dash inside a chapter file fails the validation."""
    skill_dir = _write_skill(tmp_path)
    (skill_dir / "chapters" / "01-intro.md").write_text(
        "# Intro\n\nChapter one " + EN_DASH + " with a dash.\n",
        encoding="utf-8",
    )

    with pytest.raises(ExtractionError, match="OpenBot bundle validation failed"):
        build_openbot_pack(skill_dir)

    errors = validate_skill_bundle(skill_dir)
    assert any("01-intro.md" in error for error in errors)


def test_dash_in_bot_instructions_is_rejected(tmp_path):
    """A dash in the bot instructions fails the validation."""
    skill_dir = _write_skill(tmp_path)
    pack_dir = skill_dir / "openbot-pack"
    pack_dir.mkdir(exist_ok=True)
    (pack_dir / "bot-instructions.md").write_text(
        "# Custom instructions\n\nUse the bundle " + EM_DASH + " always.\n",
        encoding="utf-8",
    )

    with pytest.raises(ExtractionError, match="OpenBot bundle validation failed"):
        build_openbot_pack(skill_dir)

    errors = validate_skill_bundle(skill_dir)
    assert any("bot-instructions.md" in error for error in errors)


def test_dash_in_openbot_skill_is_rejected(tmp_path):
    """A dash in openbot-skill.md fails the validation."""
    skill_dir = _write_skill(tmp_path)
    pack_dir = skill_dir / "openbot-pack"
    pack_dir.mkdir(exist_ok=True)
    (pack_dir / "openbot-skill.md").write_text(
        "# OpenBot Skill\n\nSummary " + EN_DASH + " rejected.\n",
        encoding="utf-8",
    )

    with pytest.raises(ExtractionError, match="OpenBot bundle validation failed"):
        build_openbot_pack(skill_dir)

    errors = validate_skill_bundle(skill_dir)
    assert any("openbot-skill.md" in error for error in errors)


def test_bot_instructions_over_4800_chars_is_rejected(tmp_path):
    """bot-instructions.md exceeding 4800 chars fails validation."""
    skill_dir = _write_skill(tmp_path)
    pack_dir = skill_dir / "openbot-pack"
    pack_dir.mkdir(exist_ok=True)
    (pack_dir / "bot-instructions.md").write_text("a" * 4801, encoding="utf-8")

    with pytest.raises(ExtractionError, match="OpenBot bundle validation failed"):
        build_openbot_pack(skill_dir)

    errors = validate_skill_bundle(skill_dir)
    assert any("4800" in error and "bot-instructions.md" in error for error in errors)


def test_validate_reports_missing_skill_md(tmp_path):
    """The gate names the missing file instead of failing silently."""
    empty = tmp_path / "empty-skill"
    empty.mkdir()

    errors = validate_skill_bundle(empty)

    assert any("SKILL.md" in error for error in errors)


def test_validate_reports_missing_openbot_skill_and_config(tmp_path):
    """The gate rejects packs missing openbot-skill.md or bot-config.json."""
    skill_dir = _write_skill(tmp_path)
    build_openbot_pack(skill_dir)

    (skill_dir / "openbot-pack" / "openbot-skill.md").unlink()
    (skill_dir / "openbot-pack" / "bot-config.json").unlink()

    errors = validate_skill_bundle(skill_dir)
    assert any("openbot-skill.md" in error for error in errors)
    assert any("bot-config.json" in error for error in errors)


def test_validate_rejects_a_broken_bundle(tmp_path):
    """A zip that does not open, or that misses SKILL.md, fails the gate."""
    skill_dir = _write_skill(tmp_path)
    pack_dir = skill_dir / "openbot-pack"
    pack_dir.mkdir(exist_ok=True)

    (pack_dir / "skill-bundle.zip").write_bytes(b"not a zip file at all")
    errors = validate_skill_bundle(skill_dir)
    assert any("zip" in error for error in errors)

    with zipfile.ZipFile(pack_dir / "skill-bundle.zip", "w") as archive:
        archive.writestr("glossary.md", "# Glossary\n")
    errors = validate_skill_bundle(skill_dir)
    assert any("SKILL.md" in error for error in errors)
