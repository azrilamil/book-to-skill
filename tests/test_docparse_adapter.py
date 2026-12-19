import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from book_to_skill.exceptions import ExtractionError  # noqa: E402
from book_to_skill.parsers import docparse_adapter  # noqa: E402
from book_to_skill.parsers.docparse_adapter import (  # noqa: E402
    docparse_available,
    extract_with_docparse,
)
from book_to_skill.utils import (  # noqa: E402
    extract_single_file,
    parse_arguments,
    parse_extended_flags,
)

PDF_NAME = "book.pdf"


def _runner(
    tmp_path,
    *,
    plan=None,
    parse_text="# Extracted\n",
    parse_stdout="",
    escalate_stdout="",
    codes=None,
):
    """Fake `subprocess.run` that writes the output files docparse would write.

    Returns the fake function and the list of recorded command lists.
    """
    calls = []
    codes = codes or {}

    def fake_run(cmd, *args, **kwargs):
        cmd = list(cmd)
        calls.append(cmd)
        step = cmd[1]
        returncode = codes.get(step, 0)
        if returncode == 0:
            out = Path(cmd[cmd.index("-o") + 1])
            if step == "plan":
                out.write_text(json.dumps(plan or {}), encoding="utf-8")
            else:
                out.write_text(parse_text, encoding="utf-8")
        stdout = ""
        if step == "escalate":
            stdout = escalate_stdout
        elif step == "parse":
            stdout = parse_stdout
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=returncode,
            stdout=stdout,
            stderr="docparse stderr" if returncode else "",
        )

    return fake_run, calls


def _pdf(tmp_path):
    pdf = tmp_path / PDF_NAME
    pdf.write_bytes(b"%PDF-1.4\nfixture")
    return str(pdf)


def test_docparse_available_true():
    with patch("shutil.which", return_value="/usr/local/bin/docparse"):
        assert docparse_available() is True


def test_docparse_available_false():
    with patch("shutil.which", return_value=None):
        assert docparse_available() is False


def test_missing_cli_raises_extraction_error(tmp_path):
    with patch("shutil.which", return_value=None):
        with pytest.raises(ExtractionError, match="not on PATH"):
            extract_with_docparse(_pdf(tmp_path), workdir=tmp_path / "work")


def test_local_only_runs_parse_and_spends_no_credits(tmp_path):
    workdir = tmp_path / "work"
    fake_run, calls = _runner(
        tmp_path,
        parse_text="# Local\n",
        parse_stdout=json.dumps({"ocr_backend": "ocria-nano"}),
    )
    with patch.object(docparse_adapter, "docparse_available", return_value=True):
        with patch.object(docparse_adapter.subprocess, "run", fake_run):
            text, meta = extract_with_docparse(
                _pdf(tmp_path), workdir=workdir, local_only=True
            )

    assert text == "# Local\n"
    assert meta == {
        "method": "liteparse_local",
        "credits_spent": 0,
        "cloud_pages": [],
        "tier_map": {},
        "tier_counts": {},
        "ocr_backend": "ocria-nano",
    }
    assert len(calls) == 1
    assert calls[0][0] == "docparse"
    assert calls[0][1] == "parse"
    assert calls[0][2].endswith(PDF_NAME)
    assert calls[0][3] == "-o"
    assert calls[0][-1] == "--json"
    assert (workdir / "docparse_output.md").is_file()


def test_empty_cloud_pages_falls_back_to_local_parse(tmp_path):
    workdir = tmp_path / "work"
    fake_run, calls = _runner(
        tmp_path,
        plan={
            "cloud_pages": [],
            "tier_map": {"hard": []},
            "ocr_backend": "ocria-nano",
            "projected_credits": 0,
        },
        parse_text="# Local\n",
    )
    with patch.object(docparse_adapter, "docparse_available", return_value=True):
        with patch.object(docparse_adapter.subprocess, "run", fake_run):
            text, meta = extract_with_docparse(_pdf(tmp_path), workdir=workdir)

    assert text == "# Local\n"
    assert meta["method"] == "liteparse_local"
    assert meta["credits_spent"] == 0
    assert meta["cloud_pages"] == []
    assert meta["tier_map"] == {"hard": []}
    assert meta["tier_counts"] == {"hard": 0}
    assert meta["ocr_backend"] == "ocria-nano"
    assert meta["projected_credits"] == 0
    assert [call[1] for call in calls] == ["plan", "parse"]
    assert "--difficult-tier" not in calls[0]
    assert (workdir / "docparse_plan.json").is_file()


@pytest.mark.parametrize("difficult_tier", [None, "auto"])
def test_default_and_auto_omit_difficult_tier_flag_and_report_cascade_telemetry(
    tmp_path, difficult_tier
):
    workdir = tmp_path / "work"
    fake_run, calls = _runner(
        tmp_path,
        plan={
            "cloud_pages": [2, 3],
            "tier_map": {"cost_effective": [2], "agentic": [3]},
            "ocr_backend": "ocria-nano",
            "projected_credits": 15,
        },
        parse_text="# Cascade\n",
        escalate_stdout=json.dumps(
            {
                "credits_spent": 15,
                "cloud_pages": [2, 3],
                "ocr_backend": "ocria-nano",
                "job_ids": ["job-1"],
                "failed_pages": [],
            }
        ),
    )
    kwargs = {"workdir": workdir}
    if difficult_tier is not None:
        kwargs["difficult_tier"] = difficult_tier

    with patch.object(docparse_adapter, "docparse_available", return_value=True):
        with patch.object(docparse_adapter.subprocess, "run", fake_run):
            text, meta = extract_with_docparse(_pdf(tmp_path), **kwargs)

    assert text == "# Cascade\n"
    assert "--difficult-tier" not in calls[0]
    assert meta["ocr_backend"] == "ocria-nano"
    assert meta["tier_counts"] == {"cost_effective": 1, "agentic": 1}


def test_agentic_escalation_uses_latest_version(tmp_path):
    workdir = tmp_path / "work"
    fake_run, calls = _runner(
        tmp_path,
        plan={
            "cloud_pages": [3, 4],
            "tier_map": {"hard": [3, 4]},
            "ocr_backend": "ocria-nano",
            "projected_credits": 20,
        },
        parse_text="# Hybrid\n",
        escalate_stdout=json.dumps(
            {
                "credits_spent": 18,
                "cloud_pages": [3, 4],
                "job_ids": ["job-1"],
                "failed_pages": [],
            }
        ),
    )
    with patch.object(docparse_adapter, "docparse_available", return_value=True):
        with patch.object(docparse_adapter.subprocess, "run", fake_run):
            text, meta = extract_with_docparse(
                _pdf(tmp_path), workdir=workdir, difficult_tier="agentic"
            )

    assert text == "# Hybrid\n"
    assert meta["method"] == "docparse_hybrid"
    assert meta["credits_spent"] == 18
    assert meta["cloud_pages"] == [3, 4]
    assert meta["tier_map"] == {"hard": [3, 4]}
    assert meta["tier_counts"] == {"hard": 2}
    assert meta["ocr_backend"] == "ocria-nano"
    assert meta["job_ids"] == ["job-1"]
    assert meta["failed_pages"] == []

    plan_call = calls[0]
    assert plan_call[0] == "docparse"
    assert plan_call[1] == "plan"
    assert plan_call[2].endswith(PDF_NAME)
    assert plan_call[3] == "-o"
    assert "--difficult-tier" in plan_call
    assert plan_call[plan_call.index("--difficult-tier") + 1] == "agentic"

    escalate_call = calls[1]
    assert escalate_call[:2] == ["docparse", "escalate"]
    assert "--version" in escalate_call
    assert escalate_call[escalate_call.index("--version") + 1] == "latest"
    assert "--confirm" not in escalate_call


def test_projected_credits_above_max_credits_raises(tmp_path):
    fake_run, calls = _runner(
        tmp_path,
        plan={"cloud_pages": [1], "projected_credits": 900},
    )
    with patch.object(docparse_adapter, "docparse_available", return_value=True):
        with patch.object(docparse_adapter.subprocess, "run", fake_run):
            with pytest.raises(ExtractionError, match="exceeds max_credits=500"):
                extract_with_docparse(_pdf(tmp_path), workdir=tmp_path / "work")

    assert [call[1] for call in calls] == ["plan"]


def test_confirm_credits_overrides_max_credits_and_passes_confirm(tmp_path):
    fake_run, calls = _runner(
        tmp_path,
        plan={"cloud_pages": [1], "projected_credits": 900},
        parse_text="# Hybrid\n",
        escalate_stdout=json.dumps({"credits_spent": 900, "cloud_pages": [1]}),
    )
    with patch.object(docparse_adapter, "docparse_available", return_value=True):
        with patch.object(docparse_adapter.subprocess, "run", fake_run):
            text, meta = extract_with_docparse(
                _pdf(tmp_path),
                workdir=tmp_path / "work",
                max_credits=500,
                confirm_credits=True,
            )

    assert text == "# Hybrid\n"
    assert meta["credits_spent"] == 900
    escalate_call = calls[-1]
    assert escalate_call[0] == "docparse"
    assert escalate_call[1] == "escalate"
    assert "--confirm" in escalate_call


def test_exit_code_10_raises_confirmation_error(tmp_path):
    fake_run, _calls = _runner(
        tmp_path,
        plan={"cloud_pages": [1], "projected_credits": 10},
        codes={"escalate": 10},
    )
    with patch.object(docparse_adapter, "docparse_available", return_value=True):
        with patch.object(docparse_adapter.subprocess, "run", fake_run):
            with pytest.raises(ExtractionError, match="--confirm-credits"):
                extract_with_docparse(_pdf(tmp_path), workdir=tmp_path / "work")


def test_exit_code_11_raises_credits_exhausted_error(tmp_path):
    fake_run, _calls = _runner(
        tmp_path,
        plan={"cloud_pages": [1], "projected_credits": 10},
        codes={"escalate": 11},
    )
    with patch.object(docparse_adapter, "docparse_available", return_value=True):
        with patch.object(docparse_adapter.subprocess, "run", fake_run):
            with pytest.raises(ExtractionError, match="credits exhausted"):
                extract_with_docparse(_pdf(tmp_path), workdir=tmp_path / "work")


def test_escalate_failure_with_bad_json_still_reports_metadata(tmp_path):
    fake_run, _calls = _runner(
        tmp_path,
        plan={"cloud_pages": [1], "projected_credits": 5},
        parse_text="# Hybrid\n",
        escalate_stdout="not json",
    )
    with patch.object(docparse_adapter, "docparse_available", return_value=True):
        with patch.object(docparse_adapter.subprocess, "run", fake_run):
            text, meta = extract_with_docparse(_pdf(tmp_path), workdir=tmp_path / "work")

    assert text == "# Hybrid\n"
    assert meta["method"] == "docparse_hybrid"
    assert meta["credits_spent"] == 0
    assert meta["cloud_pages"] == [1]


def test_parse_arguments_accepts_docparse_mode_and_extended_flags(capsys):
    """The docparse flags are consumed by the parser, not treated as inputs."""
    argv = [
        "book-to-skill",
        "--mode",
        "docparse",
        "--difficult-tier",
        "agentic",
        "--max-credits",
        "300",
        "--confirm-credits",
        "--local-only",
        "book.pdf",
    ]

    paths, mode, _install_mode = parse_arguments(argv)

    assert paths == ["book.pdf"]
    assert mode == "docparse"

    stderr = capsys.readouterr().err
    assert "Unknown flag" not in stderr


def test_parse_extended_flags_reads_the_docparse_options():
    """The extended flags carry the docparse options and their defaults."""
    argv = [
        "book-to-skill",
        "--mode",
        "docparse",
        "--difficult-tier",
        "agentic",
        "--max-credits",
        "300",
        "--confirm-credits",
        "--local-only",
        "book.pdf",
    ]

    flags = parse_extended_flags(argv)

    assert flags["difficult_tier"] == "agentic"
    assert flags["max_credits"] == 300
    assert flags["confirm_credits"] is True
    assert flags["local_only"] is True
    assert flags["pack_openbot"] is None


def test_parse_extended_flags_defaults():
    """Without flags the defaults match the adapter defaults."""
    assert parse_extended_flags(["book-to-skill", "book.pdf"]) == {
        "difficult_tier": "auto",
        "max_credits": 500,
        "confirm_credits": False,
        "local_only": False,
        "pack_openbot": None,
    }


def test_parse_extended_flags_accepts_difficult_tier_auto():
    """Explicit `--difficult-tier auto` is parsed cleanly."""
    flags = parse_extended_flags(
        ["book-to-skill", "--mode", "docparse", "--difficult-tier", "auto", "book.pdf"]
    )
    assert flags["difficult_tier"] == "auto"


def test_parse_extended_flags_falls_back_on_bad_max_credits():
    """A non numeric credit limit falls back to the default."""
    flags = parse_extended_flags(["book-to-skill", "--max-credits", "lots", "book.pdf"])
    assert flags["max_credits"] == 500


def test_extract_single_file_docparse_mode_skips_the_image_only_gate(tmp_path, capsys):
    """Docparse handles scanned PDFs, so the image-only refusal must not fire."""
    pdf = tmp_path / PDF_NAME
    pdf.write_bytes(b"%PDF-1.4\nfixture")
    telemetry = {"method": "docparse_hybrid", "credits_spent": 12}

    with patch("book_to_skill.utils.looks_image_only", return_value=True):
        with patch(
            "book_to_skill.utils.extract_with_docparse",
            return_value=("# Chapter 1\n\nBody.\n", telemetry),
        ) as fake_extract:
            result = extract_single_file(
                pdf,
                "docparse",
                "no",
                docparse_opts={"difficult_tier": "agentic", "max_credits": 300},
            )

    assert fake_extract.called
    assert result["extraction_method"] == "docparse_hybrid"
    assert result["docparse_telemetry"] == telemetry
    assert "Chapter 1" in result["text"]
    assert "OCRia-nano-1.5 + LlamaParse OCRia-1.7" in capsys.readouterr().out


def test_extract_single_file_docparse_options_are_forwarded(tmp_path):
    """The docparse options reach the adapter unchanged."""
    pdf = tmp_path / PDF_NAME
    pdf.write_bytes(b"%PDF-1.4\nfixture")

    with patch("book_to_skill.utils.looks_image_only", return_value=True):
        with patch(
            "book_to_skill.utils.extract_with_docparse",
            return_value=("text\n", {"method": "liteparse_local"}),
        ) as fake_extract:
            extract_single_file(
                pdf,
                "docparse",
                "no",
                docparse_opts={"difficult_tier": "agentic", "local_only": True},
            )

    kwargs = fake_extract.call_args.kwargs
    assert kwargs["difficult_tier"] == "agentic"
    assert kwargs["local_only"] is True


def test_cli_pack_openbot_prints_the_pack_result(tmp_path, capsys):
    """`pack-openbot <skill_dir>` builds the pack and prints it as JSON."""
    from book_to_skill import cli

    skill_dir = tmp_path / "clean-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: clean-skill\ndescription: A clean skill\n---\n\n# Clean skill\n",
        encoding="utf-8",
    )
    (skill_dir / "glossary.md").write_text("# Glossary\n\nA term.\n", encoding="utf-8")
    (skill_dir / "patterns.md").write_text("# Patterns\n\nA pattern.\n", encoding="utf-8")
    (skill_dir / "cheatsheet.md").write_text("# Cheatsheet\n\nA row.\n", encoding="utf-8")

    argv = sys.argv
    sys.argv = ["book-to-skill", "pack-openbot", str(skill_dir)]
    try:
        cli.main()
    finally:
        sys.argv = argv

    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["slug"] == "clean-skill"
    assert (skill_dir / "openbot-pack" / "skill-bundle.zip").is_file()
    assert (skill_dir / "openbot-pack" / "openbot-skill.md").is_file()
    assert (skill_dir / "openbot-pack" / "bot-instructions.md").is_file()
    assert (skill_dir / "openbot-pack" / "bot-config.json").is_file()


def test_parse_extended_flags_reads_pack_openbot():
    """`--pack-openbot <skill_dir>` is captured and kept out of input paths."""
    argv = ["book-to-skill", "--pack-openbot", "/tmp/my-skill"]
    paths, _, _ = parse_arguments(argv)
    flags = parse_extended_flags(argv)
    assert paths == []
    assert flags["pack_openbot"] == "/tmp/my-skill"
