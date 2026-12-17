"""Adapter for the `docparse` CLI.

The CLI plans a PDF page by page, sends only the hard pages to LlamaParse, and
keeps the easy pages on a local parser. The adapter exposes that hybrid flow as
one call so the extractor can stay unaware of the plan and escalate steps.

Credit handling is explicit. A plan that needs more credits than the caller
allows stops with an `ExtractionError` before any credits are spent, and the
`docparse` exit codes 10 and 11 are translated into the same error type.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from book_to_skill.exceptions import ExtractionError


def _parse_json_stdout(stdout: str) -> dict:
    """Parse JSON object from CLI stdout, returning an empty dict on failure."""
    if not stdout:
        return {}
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _compute_tier_counts(tier_map: object) -> dict[str, int]:
    """Compute per-tier page counts from `plan["tier_map"]`."""
    if not isinstance(tier_map, dict):
        return {}
    counts: dict[str, int] = {}
    for key, value in tier_map.items():
        if isinstance(value, (list, tuple, set)):
            counts[str(key)] = len(value)
        elif isinstance(value, int) and not isinstance(value, bool):
            counts[str(key)] = value
        elif isinstance(value, str) and value:
            counts[value] = counts.get(value, 0) + 1
    return counts


def docparse_available() -> bool:
    """True when the `docparse` CLI is on PATH."""
    return shutil.which("docparse") is not None


def extract_with_docparse(
    pdf_path: str,
    *,
    workdir: Path,
    difficult_tier: str | None = None,
    max_credits: int = 500,
    confirm_credits: bool = False,
    local_only: bool = False,
) -> tuple[str, dict]:
    """Extract `pdf_path` through the docparse CLI.

    Returns the markdown text and a metadata dict describing how the
    extraction happened. Raises `ExtractionError` when the CLI is missing, a
    step fails, or the escalation would cost more credits than allowed.
    """
    if not docparse_available():
        raise ExtractionError("docparse CLI is not on PATH on eq13")

    workdir.mkdir(parents=True, exist_ok=True)
    md_out = workdir / "docparse_output.md"
    plan_out = workdir / "docparse_plan.json"

    if local_only:
        result = subprocess.run(
            ["docparse", "parse", pdf_path, "-o", str(md_out), "--json"],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 or not md_out.is_file():
            raise ExtractionError(
                f"docparse parse failed ({result.returncode}): {result.stderr}"
            )
        parse_data = _parse_json_stdout(result.stdout)
        return (
            md_out.read_text(encoding="utf-8"),
            {
                "method": "liteparse_local",
                "credits_spent": 0,
                "cloud_pages": [],
                "tier_map": {},
                "tier_counts": {},
                "ocr_backend": parse_data.get("ocr_backend"),
            },
        )

    plan_cmd = [
        "docparse",
        "plan",
        pdf_path,
        "-o",
        str(plan_out),
    ]
    if difficult_tier and difficult_tier != "auto":
        plan_cmd.extend(["--difficult-tier", difficult_tier])
    plan_cmd.append("--json")

    result = subprocess.run(
        plan_cmd,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not plan_out.is_file():
        raise ExtractionError(
            f"docparse plan failed ({result.returncode}): {result.stderr}"
        )

    plan = json.loads(plan_out.read_text(encoding="utf-8"))

    if not plan.get("cloud_pages"):
        result = subprocess.run(
            ["docparse", "parse", pdf_path, "-o", str(md_out), "--json"],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 or not md_out.is_file():
            raise ExtractionError(
                f"docparse parse failed ({result.returncode}): {result.stderr}"
            )
        parse_data = _parse_json_stdout(result.stdout)
        tier_map = plan.get("tier_map", {})
        return (
            md_out.read_text(encoding="utf-8"),
            {
                "method": "liteparse_local",
                "credits_spent": 0,
                "cloud_pages": [],
                "tier_map": tier_map,
                "tier_counts": _compute_tier_counts(tier_map),
                "ocr_backend": parse_data.get("ocr_backend") or plan.get("ocr_backend"),
                "projected_credits": int(plan.get("projected_credits") or 0),
            },
        )

    projected = int(plan.get("projected_credits") or 0)
    if projected > max_credits and not confirm_credits:
        raise ExtractionError(
            f"LlamaParse escalation requires {projected} credits "
            f"(exceeds max_credits={max_credits}); "
            "rerun with --confirm-credits or --local-only."
        )

    cmd = [
        "docparse",
        "escalate",
        "--plan",
        str(plan_out),
        "-o",
        str(md_out),
        "--version",
        "latest",
        "--json",
    ]
    if confirm_credits:
        cmd.append("--confirm")
    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode == 10:
        raise ExtractionError(
            "docparse escalate requires --confirm-credits for this credit cost."
        )
    if result.returncode == 11:
        raise ExtractionError(
            "LlamaParse credits exhausted; rerun with --local-only or check docparse ledger."
        )
    if result.returncode != 0 or not md_out.is_file():
        raise ExtractionError(
            f"docparse escalate failed ({result.returncode}): {result.stderr}"
        )

    data = _parse_json_stdout(result.stdout)
    tier_map = plan.get("tier_map", {})

    return (
        md_out.read_text(encoding="utf-8"),
        {
            "method": "docparse_hybrid",
            "credits_spent": int(data.get("credits_spent", 0)),
            "cloud_pages": list(data.get("cloud_pages", plan.get("cloud_pages", []))),
            "tier_map": tier_map,
            "tier_counts": _compute_tier_counts(tier_map),
            "ocr_backend": data.get("ocr_backend") or plan.get("ocr_backend"),
            "job_ids": list(data.get("job_ids", [])),
            "failed_pages": list(data.get("failed_pages", [])),
        },
    )
