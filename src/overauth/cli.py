"""Command-line interface for Overauth."""

import argparse
import json
from importlib.resources import files
from pathlib import Path

from . import __version__
from .engine import run
from .permissions import score_snapshot
from .reporting import build_review_history, build_review_queue
from .storage import write_private_text


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("value must be greater than zero")
    return number


def _add_audit_arguments(parser):
    parser.add_argument("--source-root", required=True, help="application source directory")
    parser.add_argument("--target-url", required=True, help="authorized application origin, e.g. http://127.0.0.1:8000")
    parser.add_argument("--config", required=True,
        help="local JSON containing test identities and object fixtures; credentials are not sent to the model")
    parser.add_argument("--include", action="append", default=[], help="source glob to include (repeatable)")
    parser.add_argument("--exclude", action="append", default=[], help="source glob to exclude (repeatable)")
    parser.add_argument("--redact", action="append", default=[],
        help="regex to redact from source before model submission (repeatable)")
    parser.add_argument("--allow-host", action="append", default=[],
        help="explicitly authorize a non-loopback target hostname (repeatable)")
    parser.add_argument("--max-files", type=positive_int, default=180)
    parser.add_argument("--max-workers", type=positive_int, default=8,
        help="maximum concurrent temporary analysis tasks")
    parser.add_argument("--max-requests", type=positive_int, default=80)
    parser.add_argument("--dynamic-timeout", type=positive_int, default=90,
        help="seconds allowed for dynamic planning and reconciliation model calls")
    parser.add_argument("--backend", choices=["claude_cli", "ollama", "openai_compatible"],
        default="claude_cli")
    parser.add_argument("--model", default=None,
        help="model name; Claude CLI uses its configured default if omitted")
    parser.add_argument("--claude-command", default="claude")
    parser.add_argument("--claude-effort", choices=["low", "medium", "high", "xhigh", "max"], default="low")
    parser.add_argument("--ollama-url", dest="ollama", default="http://127.0.0.1:11434")
    parser.add_argument("--api-base-url", default="https://api.openai.com/v1",
        help="base URL for an OpenAI-compatible chat completions API")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY",
        help="environment variable containing the OpenAI-compatible API key")
    parser.add_argument("--output", default="overauth-report.json",
        help="JSON report path (default: ./overauth-report.json)")
    parser.add_argument("--force", action="store_true", help="replace an existing regular report file")
    parser.add_argument("--include-response-excerpts", action="store_true",
        help="store sanitized response excerpts in the report; may include application data")
    parser.add_argument("--skip-business-model", action="store_true",
        help="skip autonomous business-model extraction for an ablation comparison")


def _write_review_json(data, output):
    rendered = json.dumps(data, ensure_ascii=False, indent=2)
    if output is None:
        print(rendered)
    else:
        write_private_text(output, rendered + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="overauth",
        description="Source-guided, evidence-bound authorization audit tool.")
    parser.add_argument("--version", action="version", version=f"overauth {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    audit = commands.add_parser("audit", help="run source analysis and authorized dynamic checks")
    _add_audit_arguments(audit)

    init_config = commands.add_parser("init-config", help="write a starter test-identity configuration")
    init_config.add_argument("--output", default="overauth.config.json")
    init_config.add_argument("--force", action="store_true", help="replace an existing output file")

    review_queue = commands.add_parser("review-queue", help="list items needing review from a local audit report")
    review_queue.add_argument("report", type=Path, help="Overauth audit report")
    review_queue.add_argument("--output", type=Path, help="write to a new JSON file instead of standard output")

    review_history = commands.add_parser("review-history", help="summarize selected case results from local reports")
    review_history.add_argument("--review-id", required=True, help="stable label for the manually reviewed case")
    review_history.add_argument("--attempt", action="append", required=True, nargs=2, metavar=("REPORT", "CASE_ID"),
        help="select a case from a prior report. Repeat in run order")
    review_history.add_argument("--output", type=Path, help="write to a new JSON file instead of standard output")

    score = commands.add_parser("score-observations", help="grade local observations against a permission snapshot")
    score.add_argument("policy", type=Path)
    score.add_argument("evidence", type=Path)
    score.add_argument("--output", type=Path, help="write to a new JSON file instead of standard output")

    args = parser.parse_args(argv)
    if args.command == "score-observations":
        try:
            policy = json.loads(args.policy.read_text(encoding="utf-8"))
            evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
            _write_review_json(score_snapshot(policy, evidence), args.output)
        except (OSError, ValueError) as error:
            score.error(str(error))
        return
    if args.command == "init-config":
        output = Path(args.output).expanduser()
        if output.exists() and not args.force:
            parser.error(f"{output} already exists; pass --force to replace it")
        written = write_private_text(output,
            files("overauth").joinpath("config.example.json").read_text(encoding="utf-8"),
            overwrite=args.force)
        print(json.dumps({"config": str(written)}, ensure_ascii=False))
        return
    if args.command == "review-queue":
        try:
            path = args.report.expanduser().resolve()
            queue = build_review_queue(json.loads(path.read_text(encoding="utf-8")))
            _write_review_json({"source_report": str(path), **queue}, args.output)
        except (OSError, ValueError) as error:
            review_queue.error(str(error))
        return
    if args.command == "review-history":
        try:
            history = build_review_history(args.review_id, args.attempt)
            _write_review_json(history, args.output)
        except (OSError, ValueError) as error:
            review_history.error(str(error))
        return
    try:
        run(args)
    except (OSError, ValueError) as error:
        audit.error(str(error))
