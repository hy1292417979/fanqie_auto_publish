---
name: fanqie-publish
description: Prepare or upload Fanqie Novel chapters, create books, or replace published chapters when the user says “发送番茄小说”, “上传番茄小说”, “上传番茄”, “发布到番茄”, “创建番茄小说”, “替换番茄章节”, or invokes $fanqie-publish. Do not use for drafting chapter prose.
---

# 番茄小说作品与章节管理

Resolve the repository root as the nearest ancestor containing `publish_codex.py`. Route requests to create, publish, or replace; never substitute one mode for another.

## Safety

- Obtain the exact book name. Match one exact title and click actions only inside that unique book card. If it cannot be found, stop; never use another visible “章节管理” action.
- Treat exclusions such as “不要动某本书” as hard constraints.
- Confirm `state.json` exists without reading or printing cookies.
- Use a visible browser and ordinary controls. Do not add stealth, fingerprint masking, CAPTCHA bypass, or repeated retries after a risk warning or daily limit.
- Local CLI arguments are not sent to Fanqie, but Playwright browser actions remain detectable automation.

## Publish

Collect missing values together: exact book, positive chapter count, AI disclosure (default yes), and scheduling (default off; if enabled require the first local time and default subsequent chapters to 60-minute intervals).

Treat “发送番茄小说”, “上传番茄小说”, and “上传番茄” as the same chapter-preparation format. For every chapter, parse a leading chapter heading when present, remove that line from the body, and put its chapter number and title into their separate fields. Remove every blank body line and all whitespace characters inside non-empty body lines, including ordinary spaces, full-width spaces, tabs, and non-breaking spaces; retain one newline between the remaining non-empty lines. Remove whitespace from the title field too. Apply this only to a delivery copy or the in-memory upload value—never rewrite the formal source manuscript.

```powershell
python publish_codex.py --book "<书名>" --count <N> --ai yes
python publish_codex.py --book "<书名>" --source-dir "<外部章节目录>" --count <N> --ai yes
```

External sources are preserved. `--count N` locks the job to the first N sorted source files and skips confirmed archives on resume, so partial retries cannot drift into chapter N+1. Add AI, schedule, interval, or volume overrides only from resolved user choices. Archive only after a successful platform response.

## Create

Obtain or infer exact name, cover, 50–500 character synopsis, serial/complete mode, audience, reading tags, optional content tags, and up to two protagonists. State an inferred signing mode before execution because it is locked after creation. Do not duplicate an exact-title book.

```powershell
python publish_codex.py create-book --book "<书名>" --cover "<封面>" --synopsis-file "<简介文件>" --sign-mode serial --audience male --reading-tag "<主分类>"
```

Repeat tag and protagonist flags as needed. Verify success by refreshing the works page and finding the exact title.

## Replace

Require an exact book and one local file. Match number and title exactly once in the published list, not the draft box, and traverse chapter-table pagination when necessary. Verify the online and local title before editing. Never create a new chapter as fallback.

```powershell
python publish_codex.py replace-chapter --book "<书名>" --file "<章节文件>" --ai yes
```

If the user has not explicitly requested that overwrite, show `线上作品/章节 → 本地文件` and confirm before submission. Preserve the source file. Success requires platform business code 0.

Use the repository workflow's main-editor selection. Fanqie mounts auxiliary ProseMirror instances after the chapter body, so a generic “last visible” locator can overwrite story-summary fields instead. Require the final confirmation control and disregard autosave responses captured before its click.

After reported success, reopen the exact published chapter read-only and compare its title and whitespace-compacted main-editor body with `parse_chapter_file()` output. Only an exact match proves completion; never treat a generic successful response as sufficient.

## Stop and report

Stop on CAPTCHA, risk warning, daily limit, ambiguity, missing action, or nonzero business response. Do not repeatedly retry. Report outcomes without exposing cookies, tokens, or `state.json`.

Fanqie's [content rules](https://fanqienovel.com/writer/zone/article/7237084151751376957) prohibit meaningless bulk publishing and padding. Its [current long-form rules](https://fanqienovel.com/writer/zone/article/7639950766869839897) count new and modified text toward daily limits.
