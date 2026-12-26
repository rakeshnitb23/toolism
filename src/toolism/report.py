"""Render measure and slim reports as a terminal table, GitHub Markdown or versioned JSON (C9)."""

from __future__ import annotations

import inspect
import io
import json
import math
from collections import Counter, defaultdict, deque
from collections.abc import Sequence
from difflib import unified_diff
from typing import Any, Literal

from rich.console import Console
from rich.table import Table
from rich.text import Text

from toolism.measurement import SourcesReport, TokenReport
from toolism.models import ToolDef, ToolSet
from toolism.pipeline import SlimReport
from toolism.rules import Rule, Safety, all_rules
from toolism.verify import Verdict

__all__ = [
    "REPORT_VERSION",
    "DiffFormat",
    "Format",
    "diff_report_to_dict",
    "render_diff_report",
    "render_rules",
    "render_slim_report",
    "render_sources_report",
    "render_token_report",
    "render_tool_diff",
    "rule_to_dict",
    "slim_report_to_dict",
    "sources_report_to_dict",
    "token_report_to_dict",
]

REPORT_VERSION = 1
TOP_N = 25
Format = Literal["table", "json", "markdown"]
DiffFormat = Literal["text", "json"]


def _n(value: int) -> str:
    return f"{value:,}"


def _signed(value: int) -> str:
    return f"−{value:,}" if value > 0 else f"+{-value:,}" if value < 0 else "0"


def _pct(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 2) if whole else 0.0


def _tokenizer_note(name: str, approximate: bool) -> str:
    return f"{name} (approximate)" if approximate else name


def _console_render(renderables: Sequence[Any], width: int, color: bool) -> str:
    buffer = io.StringIO()
    console = Console(
        file=buffer,
        width=width,
        color_system="standard" if color else None,
        force_terminal=color,
        highlight=False,
        soft_wrap=False,
    )
    for item in renderables:
        console.print(item)
    return buffer.getvalue()


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[str]], align: str) -> str:
    sep = ["---:" if a == "r" else "---" for a in align]
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(sep) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


# ------------------------------------------------------------------- measure


def _usd(value: float) -> str:
    """Dollars with two decimals, or enough to show two significant digits below one cent."""
    decimals = 2
    if 0 < value < 0.1:
        decimals = min(6, 1 - math.floor(math.log10(value)))
    return f"${value:,.{decimals}f}"


def _cost(total: int, price: float) -> dict[str, float]:
    if not math.isfinite(price) or price <= 0:
        raise ValueError("--price must be a finite number greater than zero")
    per_1000 = total / 1000 * price
    if not math.isfinite(per_1000):
        raise ValueError("--price is too large for this token count")
    return {
        "usd_per_million_input_tokens": price,
        "usd_per_1000_requests": per_1000,
    }


def token_report_to_dict(report: TokenReport, *, price: float | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "toolism_report": REPORT_VERSION,
        "kind": "measure",
        "tokenizer": report.tokenizer,
        "approximate": report.approximate,
        "total_tokens": report.total,
        "tool_count": report.tool_count,
        "average_tokens": round(report.average, 2),
        "tools": [
            {"name": t.name, "tokens": t.tokens, "percent": _pct(t.tokens, report.total)}
            for t in report.tools
        ],
        "uncounted": list(report.uncounted),
        "warnings": list(report.warnings),
    }
    if price is not None:
        result["cost"] = _cost(report.total, price)
    return result


def render_token_report(
    report: TokenReport,
    fmt: Format = "table",
    *,
    width: int = 100,
    color: bool = False,
    price: float | None = None,
) -> str:
    if fmt == "json":
        return (
            json.dumps(token_report_to_dict(report, price=price), indent=2, ensure_ascii=False)
            + "\n"
        )
    ranked = sorted(report.tools, key=lambda t: (-t.tokens, t.name))
    shown, hidden = ranked[:TOP_N], ranked[TOP_N:]
    summary = (
        f"{_n(report.total)} tokens across {report.tool_count} tools "
        f"(average {report.average:,.0f}) — {_tokenizer_note(report.tokenizer, report.approximate)}"
    )
    notes = [f"Warning: {w}" for w in report.warnings]
    if hidden:
        notes.append(f"… {len(hidden)} more tools ({_n(sum(t.tokens for t in hidden))} tokens)")
    if report.uncounted:
        notes.append(f"Not counted (provider built-ins): {', '.join(report.uncounted)}")

    if price is not None:
        cost = _cost(report.total, price)
        notes.append(
            f"At {_usd(price)} per million input tokens: "
            f"{_usd(cost['usd_per_1000_requests'])} per 1,000 requests"
        )

    if fmt == "markdown":
        rows = [
            [f"`{t.name}`", _n(t.tokens), f"{_pct(t.tokens, report.total):.1f}%"] for t in shown
        ]
        parts = ["### toolism — tool definition tokens", "", summary, ""]
        parts.append(_md_table(["Tool", "Tokens", "% of total"], rows, "lrr"))
        parts += ["", *notes] if notes else []
        return "\n".join(parts) + "\n"

    table = Table(title="Tool definition tokens", title_justify="left")
    table.add_column("Tool")
    table.add_column("Tokens", justify="right")
    table.add_column("% of total", justify="right")
    for t in shown:
        table.add_row(t.name, _n(t.tokens), f"{_pct(t.tokens, report.total):.1f}%")
    return _console_render([table, Text(summary), *map(Text, notes)], width, color)


def sources_report_to_dict(report: SourcesReport) -> dict[str, Any]:
    return {
        "toolism_report": REPORT_VERSION,
        "kind": "measure_sources",
        "tokenizer": report.tokenizer,
        "approximate": report.approximate,
        "total_tokens": report.total,
        "tool_count": report.tool_count,
        "sources": [
            {
                "name": s.name,
                "tokens": s.tokens,
                "tool_count": s.tool_count,
                "percent": _pct(s.tokens, report.total),
            }
            for s in report.sources
        ],
        "not_measured": [{"name": name, "reason": reason} for name, reason in report.not_measured],
        "uncounted": list(report.uncounted),
        "warnings": list(report.warnings),
    }


def render_sources_report(
    report: SourcesReport, fmt: Format = "table", *, width: int = 100, color: bool = False
) -> str:
    """One row per source plus a total row, for ``measure --mcp-config``."""
    if fmt == "json":
        return json.dumps(sources_report_to_dict(report), indent=2, ensure_ascii=False) + "\n"
    ranked = sorted(report.sources, key=lambda s: (-s.tokens, s.name))
    summary = (
        f"{_n(report.total)} tokens across {report.tool_count} tools from "
        f"{len(report.sources)} of {len(report.sources) + len(report.not_measured)} servers "
        f"— {_tokenizer_note(report.tokenizer, report.approximate)}"
    )
    notes = [f"Warning: {w}" for w in report.warnings]
    notes += [f"Not measured: {name}: {reason}" for name, reason in report.not_measured]
    if report.uncounted:
        notes.append(f"Not counted (provider built-ins): {', '.join(report.uncounted)}")
    total_cells = ["Total", str(report.tool_count), _n(report.total), ""]

    if fmt == "markdown":
        rows = [
            [f"`{s.name}`", str(s.tool_count), _n(s.tokens), f"{_pct(s.tokens, report.total):.1f}%"]
            for s in ranked
        ]
        rows.append([f"**{cell}**" if cell else cell for cell in total_cells])
        parts = ["### toolism — tool definition tokens by server", "", summary, ""]
        parts.append(_md_table(["Server", "Tools", "Tokens", "% of total"], rows, "lrrr"))
        parts += ["", *notes] if notes else []
        return "\n".join(parts) + "\n"

    table = Table(title="Tool definition tokens by server", title_justify="left")
    table.add_column("Server")
    table.add_column("Tools", justify="right")
    table.add_column("Tokens", justify="right")
    table.add_column("% of total", justify="right")
    for s in ranked:
        table.add_row(
            s.name, str(s.tool_count), _n(s.tokens), f"{_pct(s.tokens, report.total):.1f}%"
        )
    table.add_section()
    table.add_row(*total_cells)
    return _console_render([table, Text(summary), *map(Text, notes)], width, color)


# ---------------------------------------------------------------------- slim


def _verification_summary(report: SlimReport) -> str | None:
    if not report.verification:
        return None
    verdicts = [v.verdict for v in report.verification]
    proved = sum(
        1
        for v in report.verification
        if v.verdict is Verdict.EQUIVALENT and v.method in ("identical", "annotations-only")
    )
    equivalent = verdicts.count(Verdict.EQUIVALENT)
    counterexamples = verdicts.count(Verdict.COUNTEREXAMPLE)
    rolled_back = " (rolled back)" if counterexamples else ""
    return (
        f"Verification: {equivalent} equivalent ({proved} proved, {equivalent - proved} sampled), "
        f"{verdicts.count(Verdict.SKIPPED)} skipped, {counterexamples} counterexamples{rolled_back}"
    )


def slim_report_to_dict(report: SlimReport) -> dict[str, Any]:
    return {
        "toolism_report": REPORT_VERSION,
        "kind": "slim",
        "tokenizer": report.tokenizer,
        "approximate": report.approximate,
        "attribution_tokenizer": report.attribution_tokenizer,
        "level": report.level,
        "tool_count": report.tool_count,
        "before_tokens": report.before,
        "after_tokens": report.after,
        "saved_tokens": report.saved,
        "saved_percent": round(report.saved_pct, 2),
        "passes": report.passes,
        "rules": [
            {
                "id": r.rule_id,
                "name": r.name,
                "tokens_saved": r.tokens_saved,
                "tools_changed": list(r.tools_changed),
            }
            for r in report.rules
        ],
        "tools": [
            {"name": t.name, "before": t.before, "after": t.after, "saved": t.saved}
            for t in report.tools
        ],
        "uncounted": list(report.uncounted),
        "warnings": list(report.warnings),
        "rollbacks": [
            {
                "tool": r.tool,
                "rules": list(r.rules),
                "reverted": list(r.reverted),
                "direction": r.direction,
                "example": r.example,
            }
            for r in report.rollbacks
        ],
        "verification": [
            {
                "tool": v.tool,
                "verdict": v.verdict.value,
                "method": v.method,
                "direction": v.direction,
                "reason": v.reason,
            }
            for v in report.verification
        ],
    }


def render_slim_report(
    report: SlimReport, fmt: Format = "table", *, width: int = 100, color: bool = False
) -> str:
    if fmt == "json":
        return (
            json.dumps(slim_report_to_dict(report), indent=2, ensure_ascii=False, default=str)
            + "\n"
        )
    headline = (
        f"Slimmed {report.tool_count} tools: {_n(report.before)} → {_n(report.after)} tokens "
        f"({_signed(report.saved)}, −{report.saved_pct:.1f}%) — "
        f"{_tokenizer_note(report.tokenizer, report.approximate)}, level {report.level}"
    )
    rules = [r for r in report.rules if r.tokens_saved or r.tools_changed]
    changed = sorted((t for t in report.tools if t.saved), key=lambda t: (-t.saved, t.name))
    shown = changed[:TOP_N]
    notes = [f"Warning: {w}" for w in report.warnings]
    verification = _verification_summary(report)
    if verification:
        notes.append(verification)
    if report.uncounted:
        notes.append(f"Not counted (provider built-ins): {', '.join(report.uncounted)}")
    if report.attribution_tokenizer != report.tokenizer:
        notes.append(f"Per-rule savings estimated with {report.attribution_tokenizer}.")

    if fmt == "markdown":
        parts = ["### toolism — slim report", "", headline, ""]
        if rules:
            rule_rows = [
                [f"`{r.rule_id}`", r.name, _signed(r.tokens_saved), str(len(r.tools_changed))]
                for r in rules
            ]
            parts += [_md_table(["Rule", "Name", "Tokens", "Tools"], rule_rows, "llrr"), ""]
        if shown:
            tool_rows = [
                [f"`{t.name}`", _n(t.before), _n(t.after), _signed(t.saved)] for t in shown
            ]
            parts += [_md_table(["Tool", "Before", "After", "Saved"], tool_rows, "lrrr"), ""]
        parts += notes
        return "\n".join(parts).rstrip() + "\n"

    renderables: list[Any] = [Text(headline)]
    if rules:
        rule_table = Table(title="Savings by rule", title_justify="left")
        for column, justify in (
            ("Rule", "left"),
            ("Name", "left"),
            ("Tokens", "right"),
            ("Tools", "right"),
        ):
            rule_table.add_column(column, justify=justify)  # type: ignore[arg-type]
        for r in rules:
            rule_table.add_row(
                r.rule_id, r.name, _signed(r.tokens_saved), str(len(r.tools_changed))
            )
        renderables.append(rule_table)
    if shown:
        tool_table = Table(title="Most reduced tools", title_justify="left")
        for column, justify in (
            ("Tool", "left"),
            ("Before", "right"),
            ("After", "right"),
            ("Saved", "right"),
        ):
            tool_table.add_column(column, justify=justify)  # type: ignore[arg-type]
        for t in shown:
            tool_table.add_row(t.name, _n(t.before), _n(t.after), _signed(t.saved))
        renderables.append(tool_table)
    if len(changed) > TOP_N:
        notes.insert(0, f"… {len(changed) - TOP_N} more changed tools")
    renderables += [Text(note) for note in notes]
    return _console_render(renderables, width, color)


# ---------------------------------------------------------------------- diff


def _color_diff_line(line: str) -> str:
    body = line[:-1] if line.endswith("\n") else line
    nl = "\n" if line.endswith("\n") else ""
    if body.startswith("@@"):
        return f"\x1b[36m{body}\x1b[0m{nl}"
    if body.startswith("-") and not body.startswith("---"):
        return f"\x1b[31m{body}\x1b[0m{nl}"
    if body.startswith("+") and not body.startswith("+++"):
        return f"\x1b[32m{body}\x1b[0m{nl}"
    return line


def render_tool_diff(before: ToolSet, after: ToolSet, *, color: bool = False) -> str:
    """Preview changed tool content, pairing duplicate names by stable occurrence."""
    remaining: defaultdict[str, deque[ToolDef]] = defaultdict(deque)
    for tool in after.function_tools():
        remaining[tool.name].append(tool)
    originals = before.function_tools()
    counts = Counter(tool.name for tool in originals)
    seen: Counter[str] = Counter()
    parts: list[str] = []
    for tool in originals:
        rewritten = remaining[tool.name].popleft()
        seen[tool.name] += 1
        if tool.fingerprint() == rewritten.fingerprint():
            continue
        label = json.dumps(tool.name, ensure_ascii=False)
        label = "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in label)
        if counts[tool.name] > 1:
            label += f" [{seen[tool.name]}]"
        old = json.dumps(json.loads(tool.render()), indent=2, sort_keys=True, ensure_ascii=False)
        new = json.dumps(
            json.loads(rewritten.render()), indent=2, sort_keys=True, ensure_ascii=False
        )
        parts.extend(
            unified_diff(
                [line + "\n" for line in old.split("\n")],
                [line + "\n" for line in new.split("\n")],
                fromfile=f"{label} (before)",
                tofile=f"{label} (after)",
            )
        )
    if color:
        return "".join(_color_diff_line(line) for line in parts)
    return "".join(parts)


def diff_report_to_dict(
    before: ToolSet, after: ToolSet, report: SlimReport
) -> dict[str, Any]:
    """Build a versioned ``diff`` report dictionary pairing before/after tools."""
    remaining: defaultdict[str, deque[ToolDef]] = defaultdict(deque)
    for tool in after.function_tools():
        remaining[tool.name].append(tool)

    tools_out: list[dict[str, Any]] = []
    changed_count = 0
    for orig, stat in zip(before.function_tools(), report.tools, strict=True):
        rewritten = remaining[orig.name].popleft()
        changed = orig.fingerprint() != rewritten.fingerprint()
        if changed:
            changed_count += 1
        tools_out.append(
            {
                "name": orig.name,
                "changed": changed,
                "rules": list(stat.rules),
                "before_tokens": stat.before,
                "after_tokens": stat.after,
                "before": {
                    "description": orig.description,
                    "input_schema": orig.input_schema,
                },
                "after": {
                    "description": rewritten.description,
                    "input_schema": rewritten.input_schema,
                },
            }
        )

    return {
        "toolism_report": REPORT_VERSION,
        "kind": "diff",
        "tokenizer": report.tokenizer,
        "approximate": report.approximate,
        "level": report.level,
        "tool_count": report.tool_count,
        "changed_count": changed_count,
        "before_tokens": report.before,
        "after_tokens": report.after,
        "saved_tokens": report.saved,
        "tools": tools_out,
        "uncounted": list(report.uncounted),
        "warnings": list(report.warnings),
    }


def render_diff_report(
    before: ToolSet,
    after: ToolSet,
    report: SlimReport,
    fmt: DiffFormat = "text",
    *,
    color: bool = False,
) -> str:
    """Render a diff preview as unified text or versioned JSON."""
    if fmt == "json":
        return (
            json.dumps(diff_report_to_dict(before, after, report), indent=2, ensure_ascii=False)
            + "\n"
        )
    return render_tool_diff(before, after, color=color)


# --------------------------------------------------------------------- rules


def _enabled_by(rule: type[Rule]) -> str:
    """How a user turns the rule on: by a ``--level`` or only with ``--enable``."""
    if not rule.default_enabled:
        return f"--enable {rule.id}"
    if rule.safety is Safety.SAFE:
        return "default"
    return f"--level {rule.safety.label}"


def _md_code(text: str) -> str:
    return f"`{text}`" if text.startswith("-") else text


def _rule_doc(rule: type[Rule]) -> str:
    return inspect.cleandoc(rule.__doc__ or "").replace("``", "`")


def rule_to_dict(rule: type[Rule]) -> dict[str, Any]:
    return {
        "id": rule.id,
        "name": rule.name,
        "safety": rule.safety.label,
        "default_enabled": rule.default_enabled,
        "enabled_by": _enabled_by(rule),
        "reorders": rule.reorders,
        "summary": rule.summary,
        "description": " ".join(_rule_doc(rule).split()),
        "options": [
            {"name": name, "type": spec.type.__name__, "default": spec.default, "help": spec.help}
            for name, spec in rule.option_specs.items()
        ],
    }


_SAFETY_TEXT = {
    Safety.SAFE: "Validation-equivalent; removes only provably redundant information.",
    Safety.LOSSY_ANNOTATIONS: (
        "Validation-equivalent, but may drop annotation text the model could use."
    ),
    Safety.CHANGES_VALIDATION: "May change which tool calls validate.",
}


def _rules_markdown(rules: Sequence[type[Rule]]) -> str:
    rows = [
        [f"[`{r.id}`](#{r.id.lower()}-{r.name})", r.name, r.safety.label, _md_code(_enabled_by(r))]
        for r in rules
    ]
    parts = [
        "# Rules",
        "",
        "<!-- Generated by `toolism rules --format markdown`. Do not edit by hand. -->",
        "",
        "Rules run in id order. `SL0xx` rules are **safe**: they never change which tool calls",
        "validate and only drop information the model already has. `SL1xx` rules are lossy for",
        "annotations and run with `--level annotations`. Turn any rule on or off with `--enable` /",
        "`--disable` (by id or name), and set options with `--option RULE.key=value`.",
        "",
        _md_table(["Rule", "Name", "Safety", "Enabled by"], rows, "llll"),
    ]
    for r in rules:
        parts += ["", f"## {r.id} {r.name}", "", f"**{r.summary}.**", "", _rule_doc(r)]
        parts += ["", f"- Safety: `{r.safety.label}` — {_SAFETY_TEXT[r.safety]}"]
        parts += [f"- Enabled by: {_md_code(_enabled_by(r))}"]
        if r.reorders:
            parts.append("- Reorders tools; applied after all content rules.")
        if r.option_specs:
            parts += ["", "| Option | Type | Default | Meaning |", "| --- | --- | --- | --- |"]
            parts += [
                f"| `{name}` | {spec.type.__name__} | `{json.dumps(spec.default)}` | {spec.help} |"
                for name, spec in r.option_specs.items()
            ]
    return "\n".join(parts) + "\n"


def render_rules(
    fmt: Format = "table",
    *,
    rules: Sequence[type[Rule]] | None = None,
    detail: bool = False,
    width: int = 100,
    color: bool = False,
) -> str:
    """List rules as a terminal table, JSON, or the Markdown page published as ``docs/rules.md``."""
    chosen = list(all_rules() if rules is None else rules)
    if fmt == "json":
        payload = {
            "toolism_report": REPORT_VERSION,
            "kind": "rules",
            "rules": [rule_to_dict(r) for r in chosen],
        }
        return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if fmt == "markdown":
        return _rules_markdown(chosen)
    if detail:
        renderables: list[Any] = []
        for rule in chosen:
            renderables += [
                Text(f"{rule.id} {rule.name}"),
                Text(rule.summary),
                Text(_rule_doc(rule)),
                Text(f"Safety: {rule.safety.label} — {_SAFETY_TEXT[rule.safety]}"),
                Text(f"Enabled by: {_enabled_by(rule)}"),
            ]
            if rule.reorders:
                renderables.append(Text("Reorders tools; applied after all content rules."))
            if rule.option_specs:
                options = Table(title="Options", title_justify="left")
                for header in ("Option", "Type", "Default", "Meaning"):
                    options.add_column(header)
                for name, spec in rule.option_specs.items():
                    options.add_row(name, spec.type.__name__, json.dumps(spec.default), spec.help)
                renderables.append(options)
        return _console_render(renderables, width, color)
    table = Table(title="toolism rules", title_justify="left")
    table.add_column("ID")
    table.add_column("Name")
    table.add_column("Safety")
    table.add_column("Enabled by")
    table.add_column("What it does")
    for r in chosen:
        table.add_row(r.id, r.name, r.safety.label, _enabled_by(r), r.summary)
    hint = Text("Options: toolism rules --format json; docs: docs/rules.md")
    return _console_render([table, hint], width, color)
