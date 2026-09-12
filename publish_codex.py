"""Stable command-line entry point for Codex and other agents."""

import argparse
import os
import sys

import publish
from book_workflows import BookSpec, create_book, load_synopsis, replace_chapter


def build_parser():
    parser = argparse.ArgumentParser(
        description="Publish prepared chapter files to Fanqie Writer."
    )
    parser.add_argument("--count", type=int, required=True, help="number of chapters")
    parser.add_argument(
        "--ai",
        choices=("yes", "no"),
        default="yes",
        help="AI disclosure; default: yes",
    )
    parser.add_argument(
        "--schedule",
        default="",
        help='first chapter local time, e.g. "2026-09-11 08:30"; default: off',
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=60,
        help="minutes between scheduled chapters; default: 60",
    )
    parser.add_argument(
        "--book",
        default="",
        help="exact pending and Fanqie book name; safer than --book-index",
    )
    parser.add_argument(
        "--source-dir",
        default="",
        help="external chapter directory; source files are preserved after publishing",
    )
    parser.add_argument(
        "--book-index",
        type=int,
        default=1,
        help="one-based pending book index; default: 1",
    )
    parser.add_argument(
        "--volume",
        default="",
        help="optional Fanqie volume number; default: keep current volume",
    )
    return parser


def build_create_book_parser():
    parser = argparse.ArgumentParser(description="Create a Fanqie book.")
    parser.add_argument("--book", required=True, help="exact book name")
    parser.add_argument("--cover", required=True, help="local jpg/png cover")
    parser.add_argument("--synopsis-file", required=True, help="UTF-8 synopsis text file")
    parser.add_argument(
        "--sign-mode", choices=("serial", "complete"), default="serial"
    )
    parser.add_argument("--audience", choices=("male", "female"), required=True)
    parser.add_argument("--reading-tag", action="append", required=True)
    parser.add_argument("--content-tag", action="append", default=[])
    parser.add_argument("--protagonist", action="append", default=[])
    parser.add_argument("--headless", action="store_true")
    return parser


def create_book_main(argv):
    args = build_create_book_parser().parse_args(argv)
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    spec = BookSpec(
        name=args.book,
        cover_path=os.path.abspath(args.cover),
        synopsis=load_synopsis(os.path.abspath(args.synopsis_file)),
        sign_mode=args.sign_mode,
        audience=args.audience,
        reading_tags=tuple(args.reading_tag),
        content_tags=tuple(args.content_tag),
        protagonists=tuple(args.protagonist),
    )
    result = create_book(
        spec,
        state_file=os.path.abspath(publish.STATE_FILE),
        headless=args.headless,
    )
    print(f"作品《{args.book}》：{result}")
    return 0


def build_replace_parser():
    parser = argparse.ArgumentParser(description="Replace one published chapter.")
    parser.add_argument("--book", required=True, help="exact Fanqie book name")
    parser.add_argument("--file", required=True, help="local replacement chapter")
    parser.add_argument("--ai", choices=("yes", "no"), default="yes")
    parser.add_argument("--headless", action="store_true")
    return parser


def replace_main(argv):
    args = build_replace_parser().parse_args(argv)
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    result = replace_chapter(
        book_name=args.book,
        chapter_file=args.file,
        uses_ai=args.ai == "yes",
        state_file=os.path.abspath(publish.STATE_FILE),
        headless=args.headless,
    )
    print(
        f"作品《{result['book']}》第{result['chapter']}章《{result['title']}》"
        f"替换成功，正文校验{result['characters']}字"
    )
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.count <= 0:
        raise SystemExit("--count must be greater than 0")
    if args.interval <= 0:
        raise SystemExit("--interval must be greater than 0")

    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    completed = publish.main(
        book_choice=args.book_index,
        book_name_choice=args.book or None,
        source_dir_choice=args.source_dir or None,
        publish_count_choice=args.count,
        volume_choice=args.volume,
        uses_ai=args.ai == "yes",
        schedule_choice=args.schedule,
        schedule_interval_choice=args.interval,
        non_interactive=True,
    )
    return 0 if completed else 1


def dispatch(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        if arguments and arguments[0] == "create-book":
            return create_book_main(arguments[1:])
        if arguments and arguments[0] == "replace-chapter":
            return replace_main(arguments[1:])
        return main(arguments)
    except RuntimeError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(dispatch())
