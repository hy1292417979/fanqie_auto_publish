import os
import glob
import time
import shutil
import re
import json
from datetime import datetime, timedelta
from playwright.sync_api import sync_playwright

STATE_FILE = "state.json"
CHAPTERS_DIR = "chapters"
UPLOADED_DIR = "uploaded"

# 番茄作家书籍管理首页
BOOK_MANAGE_URL = "https://fanqienovel.com/main/writer/book-manage"

DIALOG_CONTAINER_SELECTOR = ", ".join([
    '[role="dialog"]',
    '[aria-modal="true"]',
    '[class*="modal"]',
    '[class*="Modal"]',
    '[class*="dialog"]',
    '[class*="Dialog"]',
])


def _first_visible(locator):
    """Return the last visible match, which is normally the top-most portal."""
    try:
        for index in range(locator.count() - 1, -1, -1):
            candidate = locator.nth(index)
            if candidate.is_visible():
                return candidate
    except Exception:
        pass
    return None


def find_main_chapter_editor(page):
    """Return the first visible editor, which is Fanqie's chapter body.

    Fanqie mounts auxiliary ProseMirror editors for AI outline tools after the
    chapter body. Selecting the last visible match can edit “故事梗概” instead.
    """
    for selector in (".ProseMirror", ".ql-editor", '[contenteditable="true"]'):
        candidates = page.locator(selector)
        for index in range(candidates.count()):
            candidate = candidates.nth(index)
            try:
                if candidate.is_visible():
                    return candidate
            except Exception:
                continue
    return None


def _visible_dialog_with_prompt(page, prompt_texts):
    prompt_pattern = re.compile("|".join(re.escape(text) for text in prompt_texts))
    selector_groups = (
        '[role="dialog"], [aria-modal="true"]',
        '[class~="arco-modal"], [class~="semi-modal"], [class~="byte-modal"]',
        DIALOG_CONTAINER_SELECTOR,
    )
    for selector in selector_groups:
        dialogs = page.locator(selector).filter(has_text=prompt_pattern)
        visible = []
        for index in range(dialogs.count()):
            candidate = dialogs.nth(index)
            try:
                if candidate.is_visible():
                    box = candidate.bounding_box()
                    area = box["width"] * box["height"] if box else float("inf")
                    visible.append((area, candidate))
            except Exception:
                continue
        if visible:
            # Prefer the complete semantic dialog. Area is only used to choose
            # among multiple visible dialogs within the same confidence group.
            return min(visible, key=lambda item: item[0])[1]
    return None


def _visible_action(root, action_text):
    exact_pattern = re.compile(rf"^\s*{re.escape(action_text)}\s*$")
    strategies = (
        root.get_by_role("button", name=action_text, exact=True),
        root.locator("button").filter(has_text=exact_pattern),
        root.get_by_text(action_text, exact=True),
    )
    for locator in strategies:
        candidate = _first_visible(locator)
        if candidate is not None:
            try:
                if candidate.is_enabled():
                    return candidate
            except Exception:
                return candidate
    return None


def click_dialog_action(page, prompt_texts, action_text, timeout=5000):
    """Click an action in the visible dialog identified by its prompt.

    Fanqie sometimes renders modal actions as spans/divs rather than semantic
    buttons. Text matching is therefore required, while the prompt keeps the
    click scoped to the intended overlay. A dialog-relative coordinate click
    is retained as the final fallback for overlays that intercept DOM clicks.
    """
    deadline = time.monotonic() + timeout / 1000
    dialog = None
    prompt_seen = False

    def prompt_is_visible():
        return any(
            _first_visible(page.get_by_text(text, exact=False)) is not None
            for text in prompt_texts
        )

    def click_and_confirm_closed(target):
        try:
            target.click(force=True, timeout=1000)
        except Exception:
            try:
                box = target.bounding_box()
                if not box:
                    return False
                page.mouse.click(
                    box["x"] + box["width"] / 2,
                    box["y"] + box["height"] / 2,
                )
            except Exception:
                return False
        try:
            page.wait_for_function(
                "texts => !texts.some(text => document.body.innerText.includes(text))",
                list(prompt_texts),
                timeout=1200,
            )
            return True
        except Exception:
            return not prompt_is_visible()

    while time.monotonic() < deadline:
        for prompt_text in prompt_texts:
            if _first_visible(page.get_by_text(prompt_text, exact=False)) is not None:
                prompt_seen = True
                break

        if prompt_seen:
            dialog = _visible_dialog_with_prompt(page, prompt_texts)
            action = _visible_action(dialog if dialog is not None else page, action_text)
            if action is not None:
                # Start with the exact text node, then walk outward. Fanqie's
                # orange action is currently a clickable div containing a span.
                targets = [action]
                current = action
                for _ in range(3):
                    try:
                        current = current.locator("xpath=..")
                        if current.is_visible():
                            targets.append(current)
                    except Exception:
                        break
                for target in targets:
                    if click_and_confirm_closed(target):
                        return True
        page.wait_for_timeout(100)

    if prompt_seen and dialog is not None:
        try:
            box = dialog.bounding_box()
            if box:
                # Fanqie's affirmative action is at the lower right; cancel is
                # immediately to its left. Coordinates are relative to the
                # detected dialog, not to a fixed viewport size.
                x_fraction = 0.76 if action_text not in ("取消", "返回") else 0.58
                page.mouse.click(
                    box["x"] + box["width"] * x_fraction,
                    box["y"] + box["height"] - 32,
                )
                page.wait_for_timeout(500)
                return not prompt_is_visible()
        except Exception:
            pass
    return False


def _compact_text(value):
    return "".join(value.split())


def normalize_fanqie_text(lines):
    """Remove blank lines and all whitespace inside Fanqie upload text.

    Non-empty source lines remain separate paragraphs. This transforms only the
    in-memory upload value; callers retain the original chapter file unchanged.
    """
    normalized_lines = []
    for line in lines:
        normalized = "".join(line.split())
        if normalized:
            normalized_lines.append(normalized)
    return "\n".join(normalized_lines)


def fill_editor_content(page, editor, content):
    """Fill a contenteditable through native input events and verify it."""
    expected = _compact_text(content)
    if not expected:
        raise RuntimeError("章节正文为空，已停止发布")

    editor.wait_for(state="visible", timeout=5000)
    editor.fill(content, force=True)
    page.wait_for_timeout(500)
    actual = _compact_text(editor.inner_text())

    if actual != expected:
        # Some ProseMirror versions reject programmatic fill. Native text input
        # provides a second path that still updates the editor's document model.
        editor.click(force=True)
        page.keyboard.press("Control+A")
        page.keyboard.insert_text(content)
        page.wait_for_timeout(500)
        actual = _compact_text(editor.inner_text())

    if actual != expected:
        raise RuntimeError(
            f"正文注入校验失败：应为 {len(expected)} 字，编辑器实际为 {len(actual)} 字"
        )
    return len(actual)


def select_ai_usage(page, uses_ai=True, timeout=5000):
    """Select the AI disclosure in the final publish-settings dialog."""
    deadline = time.monotonic() + timeout / 1000
    choice_text = "是" if uses_ai else "否"
    while time.monotonic() < deadline:
        dialog = _visible_dialog_with_prompt(page, ("发布设置", "是否使用AI"))
        choice = _visible_action(dialog if dialog is not None else page, choice_text)
        if choice is not None:
            choice.click(timeout=1000)
            return True
        page.wait_for_timeout(100)
    return False


def parse_publish_result(body):
    """Return (success, message) from Fanqie's HTTP-200 business response."""
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return False, "发布接口返回了无法识别的数据"
    code = payload.get("code")
    message = payload.get("message") or payload.get("msg") or "未知发布错误"
    return code == 0, message


def _switch_is_checked(switch):
    aria_checked = switch.get_attribute("aria-checked")
    if aria_checked is not None:
        return aria_checked.lower() == "true"
    class_name = switch.get_attribute("class") or ""
    return any(token in class_name.lower() for token in ("checked", "active", "open"))


def configure_scheduled_publish(page, schedule_at=None, timeout=5000):
    """Keep scheduling off by default, or set an explicit local date/time."""
    dialog = _visible_dialog_with_prompt(page, ("发布设置", "定时发布"))
    if dialog is None:
        return False

    switch = _first_visible(
        dialog.locator('[role="switch"], button[class*="switch"], [class~="arco-switch"]')
    )
    if switch is None:
        return schedule_at is None

    checked = _switch_is_checked(switch)
    if schedule_at is None:
        if checked:
            switch.click(timeout=timeout)
        return True

    if not checked:
        switch.click(timeout=timeout)
        page.wait_for_timeout(500)

    datetime_input = _first_visible(dialog.locator('input[type="datetime-local"]'))
    if datetime_input is not None:
        value = schedule_at.strftime("%Y-%m-%dT%H:%M")
        datetime_input.fill(value)
        return datetime_input.input_value().startswith(value)

    visible_inputs = []
    inputs = dialog.locator('input:not([type="radio"]):not([type="checkbox"])')
    for index in range(inputs.count()):
        candidate = inputs.nth(index)
        try:
            if candidate.is_visible():
                visible_inputs.append(candidate)
        except Exception:
            continue

    if not visible_inputs:
        return False

    if len(visible_inputs) == 1:
        field = visible_inputs[0]
        field.fill(schedule_at.strftime("%Y-%m-%d %H:%M"))
        field.press("Enter")
        return bool(field.input_value())

    date_field = next(
        (field for field in visible_inputs if "日期" in (field.get_attribute("placeholder") or "")),
        visible_inputs[-2],
    )
    time_field = next(
        (field for field in visible_inputs if "时间" in (field.get_attribute("placeholder") or "")),
        visible_inputs[-1],
    )
    date_field.fill(schedule_at.strftime("%Y-%m-%d"))
    date_field.press("Enter")
    time_field.fill(schedule_at.strftime("%H:%M"))
    time_field.press("Enter")
    return bool(date_field.input_value() and time_field.input_value())


def archive_published_chapter(file_path, destination_dir, published):
    """Archive only after the final publish action has been confirmed."""
    if not published:
        raise RuntimeError("章节尚未确认发布，源文件保留在待发目录")
    os.makedirs(destination_dir, exist_ok=True)
    destination = os.path.join(os.fspath(destination_dir), os.path.basename(file_path))
    shutil.move(os.fspath(file_path), destination)
    return destination


def archive_external_chapter(file_path, destination_dir, published):
    """Archive a successful external source while preserving the source file."""
    if not published:
        raise RuntimeError("章节尚未确认发布，源文件保持不变")
    os.makedirs(destination_dir, exist_ok=True)
    destination = os.path.join(os.fspath(destination_dir), os.path.basename(file_path))
    shutil.copy2(os.fspath(file_path), destination)
    return destination


def find_existing_draft(page, chapter_num, chapter_title="", timeout=5000):
    """Open the draft box and return the matching visible chapter row."""
    draft_tab = _first_visible(page.get_by_text("草稿箱", exact=True))
    if draft_tab is None:
        return None
    draft_tab.click(timeout=timeout)
    page.wait_for_timeout(800)

    number_pattern = re.compile(rf"(?:第\s*)?{re.escape(str(chapter_num))}\s*章")
    rows = page.locator('tr, li, .chapter-item, [class*="chapter-row"]').filter(
        has_text=number_pattern
    )
    for index in range(rows.count()):
        row = rows.nth(index)
        try:
            if not row.is_visible():
                continue
            if chapter_title:
                normalized_title = chapter_title.lstrip("·：: _-—")
                if normalized_title and normalized_title not in row.inner_text():
                    continue
            return row
        except Exception:
            continue
    return None


def find_published_chapter(page, chapter_num, chapter_title="", timeout=5000):
    """Return one exact published row across long lists and pagination."""
    chapter_tab = _first_visible(page.get_by_text("章节管理", exact=True))
    if chapter_tab is None:
        return None
    chapter_tab.click(timeout=timeout)
    page.wait_for_timeout(800)

    number_pattern = re.compile(rf"第\s*0*{int(chapter_num)}\s*章(?:\D|$)")
    rows = page.locator("tr").filter(has_text=number_pattern)

    def match_on_current_page():
        matches = []
        for index in range(rows.count()):
            row = rows.nth(index)
            try:
                if not row.is_visible():
                    continue
                row_text = row.inner_text()
                if chapter_title and chapter_title not in row_text:
                    continue
                matches.append(row)
            except Exception:
                continue
        if len(matches) > 1:
            raise RuntimeError(f"已发布列表存在多个第{chapter_num}章，已停止")
        return matches[0] if matches else None

    for _ in range(100):
        match = match_on_current_page()
        if match is not None:
            return match

        # Some account variants virtualize rows inside a scroll container.
        for _ in range(120):
            moved = page.evaluate(
                """() => {
                    const table = document.querySelector('table');
                    const candidates = [];
                    let node = table;
                    while (node) {
                        if (node.scrollHeight > node.clientHeight + 20) candidates.push(node);
                        node = node.parentElement;
                    }
                    const root = document.scrollingElement;
                    if (root && !candidates.includes(root)) candidates.push(root);
                    for (const target of candidates) {
                        const before = target.scrollTop;
                        const step = Math.max(target.clientHeight * 0.8, 600);
                        target.scrollTop = Math.min(
                            target.scrollTop + step,
                            target.scrollHeight - target.clientHeight
                        );
                        if (target.scrollTop > before) {
                            target.dispatchEvent(new Event('scroll', {bubbles: true}));
                            return true;
                        }
                    }
                    return false;
                }"""
            )
            if not moved:
                break
            page.wait_for_timeout(150)
            match = match_on_current_page()
            if match is not None:
                return match

        pagination = page.locator(".arco-table-pagination")
        next_button = _first_visible(
            pagination.locator('li[aria-label="下一页"]')
        )
        if next_button is None:
            break
        next_class = (next_button.get_attribute("class") or "").lower()
        if "disabled" in next_class or next_button.get_attribute("aria-disabled") == "true":
            break
        active_page = _first_visible(
            pagination.locator('li[aria-current="true"]')
        )
        active_label = active_page.get_attribute("aria-label") if active_page else ""
        next_button.click(timeout=timeout)
        try:
            page.wait_for_function(
                "label => document.querySelector('.arco-table-pagination li[aria-current=\"true\"]')?.getAttribute('aria-label') !== label",
                active_label,
                timeout=timeout,
            )
        except Exception:
            page.wait_for_timeout(800)
    return None


def _chinese_number_to_int(value):
    digits = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3,
              "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    units = {"十": 10, "百": 100, "千": 1000}
    if value.isdigit():
        return int(value)
    total = 0
    current = 0
    for char in value:
        if char in digits:
            current = digits[char]
        elif char in units:
            total += (current or 1) * units[char]
            current = 0
        else:
            raise ValueError(value)
    return total + current


def parse_chapter_file(file_path):
    """Return normalized number, title, and upload-only body for one chapter."""
    filename = os.path.basename(os.fspath(file_path))
    raw_title = os.path.splitext(filename)[0]
    with open(file_path, "r", encoding="utf-8") as chapter_file:
        lines = chapter_file.readlines()

    filename_match = re.search(r"第\s*(\d+)\s*章[\s_·:：-]*(.*)", raw_title)
    if filename_match is None:
        filename_match = re.search(r"(?:chapter|chap)[-_\s]*(\d+)(?:[-_\s]*(.*))?", raw_title, re.I)
    if filename_match is None:
        filename_match = re.search(r"^(\d+)[\s_·:：-]*(.*)", raw_title)

    first_line_match = None
    if lines:
        first_line_match = re.match(
            r"^\s*第\s*([0-9零〇一二两三四五六七八九十百千]+)\s*章[\s_·:：-]*(.*?)\s*$",
            lines[0],
        )

    filename_number = filename_match.group(1) if filename_match else ""
    first_line_number = (
        str(_chinese_number_to_int(first_line_match.group(1)))
        if first_line_match else ""
    )
    if filename_number and first_line_number:
        if int(filename_number) != int(first_line_number):
            raise RuntimeError(
                f"章节号不一致：文件名是第{int(filename_number)}章，"
                f"首行是第{int(first_line_number)}章"
            )

    chapter_num = first_line_number or filename_number
    if not chapter_num:
        raise RuntimeError(f"无法从文件名或首行识别章节号：{filename}")
    chapter_num = str(int(chapter_num))

    filename_title = filename_match.group(2).strip() if filename_match else ""
    first_line_title = first_line_match.group(2).strip() if first_line_match else ""
    chapter_title = "".join((first_line_title or filename_title).split())
    if not chapter_title:
        raise RuntimeError(f"无法从文件名或首行识别章节标题：{filename}")

    if first_line_match:
        lines = lines[1:]
    content = normalize_fanqie_text(lines)
    if not content:
        raise RuntimeError(f"章节正文为空：{filename}")
    return chapter_num, chapter_title, content


def discover_pending_books(chapters_dir=CHAPTERS_DIR):
    """Return non-empty book folders in deterministic name order."""
    books = []
    if not os.path.isdir(chapters_dir):
        return books
    for name in sorted(os.listdir(chapters_dir)):
        book_dir = os.path.join(chapters_dir, name)
        if not os.path.isdir(book_dir):
            continue
        files = sorted(glob.glob(os.path.join(book_dir, "*.txt")))
        if files:
            books.append((name, book_dir, files))
    return books


def select_pending_book(book_dirs, book_name=None, book_choice=None):
    """Select by exact book name when provided, otherwise by one-based index."""
    if book_name:
        matches = [book for book in book_dirs if book[0] == book_name]
        if len(matches) != 1:
            available = "、".join(book[0] for book in book_dirs) or "无"
            raise RuntimeError(
                f"待发目录中没有唯一匹配的作品《{book_name}》；当前为：{available}"
            )
        return matches[0]

    choice = _answer_or_prompt(book_choice, ">>> 请输入序号选择要发布的小说：")
    try:
        index = int(choice) - 1
        if index < 0 or index >= len(book_dirs):
            raise ValueError
    except ValueError as exc:
        raise RuntimeError("无效的作品序号") from exc
    return book_dirs[index]


def remaining_external_target_files(
    source_dir,
    book_name,
    target_count,
    uploaded_dir=UPLOADED_DIR,
):
    """Lock an external run to its first N files and skip confirmed archives."""
    try:
        target_count = int(target_count)
        if target_count <= 0:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise RuntimeError("外部章节目标数必须是大于0的整数") from exc

    source_files = sorted(glob.glob(os.path.join(source_dir, "*.txt")))
    target_files = source_files[:target_count]
    if len(target_files) < target_count:
        raise RuntimeError(
            f"外部目录只有{len(target_files)}个章节文件，少于目标{target_count}章"
        )
    archived_names = {
        os.path.basename(path)
        for path in glob.glob(
            os.path.join(uploaded_dir, book_name, "**", "*.txt"),
            recursive=True,
        )
    }
    return [
        path for path in target_files
        if os.path.basename(path) not in archived_names
    ]


def external_target_schedule_offsets(source_dir, target_count):
    """Map first-N external files to stable zero-based scheduling slots."""
    source_files = sorted(glob.glob(os.path.join(source_dir, "*.txt")))[:int(target_count)]
    return {
        os.path.normcase(os.path.abspath(path)): index
        for index, path in enumerate(source_files)
    }


def click_exact_book_action(page, book_name, action_text="章节管理", timeout=5000):
    """Click an action inside the unique card for an exact book title.

    This deliberately has no global fallback: selecting another book's action
    is more dangerous than stopping when Fanqie's card markup changes.
    """
    deadline = time.monotonic() + timeout / 1000
    while time.monotonic() < deadline:
        titles = page.get_by_text(book_name, exact=True)
        visible_titles = []
        for index in range(titles.count()):
            candidate = titles.nth(index)
            try:
                if candidate.is_visible():
                    visible_titles.append(candidate)
            except Exception:
                continue
        if len(visible_titles) > 1:
            raise RuntimeError(f"页面上出现多个同名作品《{book_name}》，已停止")
        if len(visible_titles) == 1:
            node = visible_titles[0]
            for _ in range(9):
                try:
                    node.hover(timeout=1000)
                    page.wait_for_timeout(150)
                    actions = node.get_by_text(action_text, exact=True)
                    visible_actions = []
                    for action_index in range(actions.count()):
                        action = actions.nth(action_index)
                        if action.is_visible():
                            visible_actions.append(action)
                    if len(visible_actions) == 1:
                        visible_actions[0].click(timeout=timeout)
                        return True
                    if len(visible_actions) > 1:
                        break
                    node = node.locator("xpath=..")
                except Exception:
                    break
        page.wait_for_timeout(200)
    raise RuntimeError(
        f"未能在作品《{book_name}》的唯一作品卡片内找到“{action_text}”，已停止"
    )

def _answer_or_prompt(value, prompt):
    if value is None:
        return input(prompt).strip()
    return str(value).strip()


def main(
    book_choice=None,
    book_name_choice=None,
    source_dir_choice=None,
    publish_count_choice=None,
    volume_choice=None,
    uses_ai=True,
    schedule_choice=None,
    schedule_interval_choice=None,
    non_interactive=False,
):
    if not os.path.exists(STATE_FILE):
        print(f"找不到登录状态文件 {STATE_FILE}，请先运行 py login.py 进行登录！")
        return
    
    # ============ 多部小说子目录管理 ============
    # 扫描 chapters/ 下所有子目录，每个子目录对应一本书
    # 同时兼容旧模式：如果 chapters/ 根目录有散落的 txt 文件，提示用户归类
    root_txt_files = glob.glob(os.path.join(CHAPTERS_DIR, "*.txt"))
    if root_txt_files:
        print(f"\n[提示] 发现 chapters/ 根目录下有 {len(root_txt_files)} 个散落的 txt 文件。")
        print(f"       多部小说管理模式要求章节放在子目录中，例如：")
        print(f"         chapters/ai编程末日/101 第101章.txt")
        print(f"         chapters/青冥独行录/001 第1章.txt")
        print(f"       请先将这些文件移入对应的书名子目录后再运行脚本。\n")
        return
    
    # 扫描子目录
    external_source = None
    schedule_offsets = {}
    if source_dir_choice:
        if not book_name_choice:
            print("    [错误] 使用外部章节目录时必须同时提供完整书名，退出。")
            return
        external_source = os.path.abspath(os.fspath(source_dir_choice))
        if publish_count_choice is not None:
            try:
                external_target_count = int(publish_count_choice)
                schedule_offsets = external_target_schedule_offsets(
                    external_source,
                    external_target_count,
                )
                external_files = remaining_external_target_files(
                    external_source,
                    book_name_choice,
                    external_target_count,
                )
            except RuntimeError as exc:
                print(f"    [错误] {exc}，退出。")
                return
            if not external_files:
                print(
                    f"作品《{book_name_choice}》的前{external_target_count}章"
                    "均已有成功归档，无需再次发布。"
                )
                return True
            publish_count_choice = len(external_files)
        else:
            external_files = sorted(glob.glob(os.path.join(external_source, "*.txt")))
        book_dirs = [(book_name_choice, external_source, external_files)] if external_files else []
    else:
        book_dirs = discover_pending_books(CHAPTERS_DIR)
    
    if not book_dirs:
        print(f"\n[{CHAPTERS_DIR}] 中没有找到任何待发章节！")
        print(f"请在 chapters/ 下按书名创建子目录并放入 txt 章节文件，例如：")
        print(f"  chapters/ai编程末日/101 第101章.txt")
        print(f"  chapters/青冥独行录/001 第1章.txt\n")
        return
    
    print(f"\n==================================================")
    print(f"即将开始【全自动】发文！多部小说隔离管理模式已启动！")
    print(f"==================================================")
    print(f"\n检测到以下小说有待发章节：\n")
    for idx, (name, _, txts) in enumerate(book_dirs, 1):
        print(f"  [{idx}] {name}  （{len(txts)} 章待发）")
    print()
    
    try:
        book_name_filter, book_chapter_dir, txt_files = select_pending_book(
            book_dirs,
            book_name=book_name_choice,
            book_choice=book_choice,
        )
    except RuntimeError as exc:
        print(f"    [错误] {exc}，退出。")
        return
    total_chapters = len(txt_files)
    
    print(f"\n已选择：【{book_name_filter}】，共 {total_chapters} 章待发")
    print(f"==================================================")
    
    # ============ 发布章节数量选择 ============
    publish_count_input = _answer_or_prompt(
        publish_count_choice,
        f"\n>>> 请输入本次要发布的章节数量（1-{total_chapters}），直接回车则发布全部：",
    )
    
    if publish_count_input == "":
        publish_count = total_chapters
        print(f"    -> 将发布全部 {publish_count} 章")
    else:
        try:
            publish_count = int(publish_count_input)
            if publish_count <= 0:
                print("    [错误] 数量必须大于 0，退出。")
                return
            if publish_count > total_chapters:
                print(f"    [提示] 输入数量 {publish_count} 大于待发总数 {total_chapters}，将发布全部章节。")
                publish_count = total_chapters
            else:
                print(f"    -> 将发布前 {publish_count} 章")
        except ValueError:
            print("    [错误] 请输入有效的数字，退出。")
            return
    
    # 截取要发布的章节列表
    txt_files = txt_files[:publish_count]
    
    print(f"\n本次发布计划：【{book_name_filter}】× {len(txt_files)} 章")
    print(f"==================================================\n")
    
    # ============ 卷号选择（决定发布后文件归档到哪个卷目录） ============
    # 直接回车 = 不执行分卷切换（番茄平台会保持上次选择的分卷）
    # 输入具体卷号 = 在浏览器中主动切换到对应分卷
    volume_input = _answer_or_prompt(
        volume_choice,
        ">>> 请输入本次发布的章节属于第几卷（如 2、3），直接回车则不执行切换分卷操作：",
    )
    
    volume_num = None  # None 表示不切换分卷
    volume_name = None
    
    if volume_input != "":
        try:
            volume_num = int(volume_input)
            if volume_num <= 0:
                print("    [错误] 卷号必须大于 0，退出。")
                return
            cn_digits = "一二三四五六七八九十"
            volume_name = f"第{cn_digits[volume_num - 1] if volume_num <= 10 else str(volume_num)}卷"
        except ValueError:
            print("    [错误] 请输入有效的数字，退出。")
            return

    schedule_input = _answer_or_prompt(
        schedule_choice,
        ">>> 是否定时发布？直接回车表示不定时；如需定时，请输入首章时间（YYYY-MM-DD HH:MM）：",
    )
    schedule_start = None
    schedule_interval_minutes = 60
    if schedule_input:
        try:
            schedule_start = datetime.strptime(schedule_input, "%Y-%m-%d %H:%M")
        except ValueError:
            print("    [错误] 定时时间格式应为 YYYY-MM-DD HH:MM，退出。")
            return
        if schedule_start <= datetime.now():
            print("    [错误] 定时时间必须晚于当前时间，退出。")
            return
        if len(txt_files) > 1:
            interval_input = _answer_or_prompt(
                schedule_interval_choice,
                ">>> 多章定时发布的间隔分钟数，直接回车默认 60 分钟：",
            )
            if interval_input:
                try:
                    schedule_interval_minutes = int(interval_input)
                    if schedule_interval_minutes <= 0:
                        raise ValueError
                except ValueError:
                    print("    [错误] 章节间隔必须是大于 0 的整数，退出。")
                    return
    
    current_uploaded_dir = os.path.join(UPLOADED_DIR, book_name_filter)
    if volume_name:
        volume_dir = os.path.join(current_uploaded_dir, volume_name)
        print(f"    -> 将切换至【{volume_name}】，发布成功后文件归档至：uploaded/{book_name_filter}/{volume_name}/\n")
    else:
        volume_dir = current_uploaded_dir
        print(f"    -> 不切换分卷（保持番茄平台当前默认），文件归档至：uploaded/{book_name_filter}/\n")
    os.makedirs(volume_dir, exist_ok=True)
    
    print("\n>>> 准备启动浏览器大魔王...")
    
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(storage_state=STATE_FILE)
        page = context.new_page()
        
        success_count = 0
        
        for file_index, file_path in enumerate(txt_files):
            filename = os.path.basename(file_path)
            chapter_num, chapter_title, content = parse_chapter_file(file_path)
            
            print(f"\n[{success_count+1}/{len(txt_files)}] 正在处理: 第{chapter_num}章 '{chapter_title}' (原文件名: {filename})")
                
            try:
                chapter_published = False
                # 1. 每次都回到后台的【我的小说】列表页，彻底摆脱嵌套死循环迷宫
                print(" -> 正在跳转回后台【我的小说】总览...")
                page.goto(BOOK_MANAGE_URL, timeout=60000)
                page.wait_for_timeout(3000) # 等待列表刷出来
                
                # 寻找特定小说的"章节管理"入口
                # 【关键】番茄工作台在有多部作品时，"章节管理"按钮默认隐藏，
                # 只有鼠标悬停到对应小说卡片上时才会浮现，因此必须先 hover 再点击。
                print(f" -> 寻找【{book_name_filter}】对应的小说卡片，准备悬停触发【章节管理】按钮...")
                
                click_exact_book_action(
                    page,
                    book_name_filter,
                    action_text="章节管理",
                    timeout=8000,
                )
                
                page.wait_for_timeout(4000) # 等待各种表格和翻页动画加载
                
                original_pages = len(context.pages)
                # 这时我们已经在【章节管理】，判断它是否弹出了新标签页
                if original_pages > 1 and context.pages[-1] != page:
                    editor_page = context.pages[-1]
                else:
                    editor_page = page
                    
                # 检查是否已存在当前章节草稿
                print(f" -> 扫描已有草稿列表，排查是否存在【第 {chapter_num} 章】的历史遗留...")
                draft_row = find_existing_draft(
                    editor_page, chapter_num, chapter_title, timeout=5000
                )
                if draft_row is not None:
                    print(f" -> 🤖 发现被中断的【草稿历史记录】！直接进入编辑，绝不重复生成第二个！")
                    edit_link = _first_visible(
                        draft_row.locator('a[href*="/publish/"]')
                    )
                    if edit_link is not None:
                        edit_link.click(force=True)
                    else:
                        raise RuntimeError("目标草稿没有编辑入口，已停止以避免新建重复章节")
                else:
                    chapter_tab = _first_visible(
                        editor_page.get_by_text("章节管理", exact=True)
                    )
                    if chapter_tab is not None:
                        chapter_tab.click(timeout=3000)
                        editor_page.wait_for_timeout(500)
                    print(" -> 确认为全新章节，点击右上角桔红色【新建章节】...")
                    new_btn = editor_page.get_by_role("button", name="新建章节").first
                    if not new_btn.is_visible():
                        new_btn = editor_page.get_by_text("新建章节").first
                    new_btn.click(force=True)
                
                page.wait_for_timeout(4000)
                
                # 【极其关键的救命补丁】：番茄在点击了【新建章节】或者【编辑】后，经常会弹出一个全新的浏览器标签页出来！
                # 之前脚本一直在死死的盯着老的列表页背景盲打空气，导致前面新的编辑页被向导弹框卡死！
                if len(context.pages) > original_pages:
                    editor_page = context.pages[-1]
                
                # 疯狂点击对付番茄弹出来的各种“功能上新”教学框、提示遮罩
                print(" -> 开始执行清道夫程序，极其凶狠地清除所有遮挡视野的新手教学卡片...")
                for _ in range(3):
                    editor_page.keyboard.press("Escape")
                    editor_page.wait_for_timeout(200)
                
                # 终极空间坐标打击法：靠文字匹配容易失效（甚至有莫名其妙的空格），我们直接找屏幕上**所有**叫“下一步”或“完成”的按钮
                # 如果它不在屏幕最顶端的标题栏（即 y 坐标 > 100），就断定它是该死的新手向导，通通点烂！
                print(" -> 启动空间坐标精确打击！自动消灭所有不在天花板上的新手引导...")
                for _ in range(10):
                    clicked_guide = False
                    try:
                        # 遍历常见的新手教学按钮文案
                        for target_text in ["下一步", "完成", "我知道了", "跳过"]:
                            # 获取这些按钮的底层 DOM 节点
                            btns = editor_page.get_by_text(target_text, exact=True).element_handles()
                            for btn in btns:
                                box = btn.bounding_box()
                                # 顶部的发布按钮极其靠上（通常 y 在20-60左右）。只要 y > 100，必是乱入的悬浮弹窗！
                                if box and box['y'] > 100:
                                    print(f"    - > 坐标 (y={int(box['y'])}) 拦截到流氓向导节点 '{target_text}'，击破！")
                                    btn.click()
                                    editor_page.wait_for_timeout(600)
                                    clicked_guide = True
                    except Exception as e:
                        pass
                    
                    if not clicked_guide:
                        break # 如果这一轮地毯式搜索没点任何非顶部按钮，代表弹窗彻底清扫干净了！
                    
                # 1.5 确认或切换分卷
                if volume_num is not None and volume_num > 1:
                    print(f" -> 开始确认/切换分卷，目标：【{volume_name}】...")
                    try:
                        # 策略：点击左上角的分卷区域触发弹窗，但要避免误点到左侧大纲的占位符
                        # 只查找可视区域内、不在 outline-placeholder 内的卷号元素
                        vol_elements = editor_page.get_by_text(re.compile(r'第[一二三四五六七八九十百]+卷')).element_handles()
                        dialog_opened = False
                        for v in vol_elements[:8]:
                            try:
                                box = v.bounding_box()
                                if not box:
                                    continue
                                # 排除不在可视区域内的元素（y < 0 或 y > 800）
                                if box['y'] < 0 or box['y'] > 800:
                                    continue
                                # 排除左侧大纲占位符（通常包含 "卷名" 文字或 class 含 outline/placeholder）
                                outer_html = v.evaluate("el => el.outerHTML") or ""
                                if "outline" in outer_html.lower() or "placeholder" in outer_html.lower() or "卷名" in outer_html:
                                    continue
                                v.click(force=True)
                                editor_page.wait_for_timeout(1000)
                                # 检测弹窗是否出现（弹窗通常含 "新建分卷" 或 "取消" 按钮）
                                if editor_page.get_by_text("新建分卷").is_visible() or editor_page.get_by_text("取消").is_visible():
                                    dialog_opened = True
                                    break
                            except Exception:
                                pass
                        
                        if dialog_opened:
                            editor_page.wait_for_timeout(500)
                            # 在弹窗/对话框容器内精确查找目标分卷选项
                            # 排除大纲占位符中的同名文本
                            target_vol = None
                            for v_name in [volume_name, f"第{volume_num}卷", f"卷{volume_num}"]:
                                candidates = editor_page.get_by_text(v_name, exact=False).element_handles()
                                for cand in candidates:
                                    try:
                                        cand_box = cand.bounding_box()
                                        if not cand_box:
                                            continue
                                        # 弹窗通常在屏幕中央偏上，排除明显不在弹窗区域的元素
                                        cand_html = cand.evaluate("el => el.outerHTML") or ""
                                        # 排除大纲占位符
                                        if "outline" in cand_html.lower() or "placeholder" in cand_html.lower() or "卷名" in cand_html:
                                            continue
                                        # 排除不在视口内的
                                        if cand_box['y'] < 0 or cand_box['y'] > 800:
                                            continue
                                        target_vol = cand
                                        break
                                    except Exception:
                                        continue
                                if target_vol:
                                    break
                                    
                            if target_vol:
                                target_vol.click(force=True)
                                editor_page.wait_for_timeout(500)
                                
                                # 点击确定按钮关闭弹窗
                                confirm_btn = editor_page.get_by_role("button", name="确定").first
                                if not confirm_btn.is_visible():
                                    confirm_btn = editor_page.get_by_text("确定", exact=True).last
                                
                                if confirm_btn.is_visible():
                                    confirm_btn.click(force=True)
                                    print(f"    - 已成功确认/切换到分卷：{volume_name}")
                                else:
                                    # 确定按钮找不到，用 Escape 兜底关闭弹窗
                                    editor_page.keyboard.press("Escape")
                                    print(f"    [警告] 未找到确定按钮，已用 Escape 关闭弹窗")
                                editor_page.wait_for_timeout(1000)
                            else:
                                print(f"    [警告] 分卷弹窗中未找到包含 {volume_name} 的选项！")
                                print("    脚本正在等待，请您手动在浏览器中点击目标卷并确定！(等待20秒...)")
                                editor_page.wait_for_timeout(20000)
                        else:
                            print("    [警告] 未能成功呼出分卷弹窗。")
                        
                        # 兜底：确保弹窗已关闭，防止遮挡后续编辑器操作
                        editor_page.wait_for_timeout(500)
                        # 如果弹窗仍然存在（取消按钮可见），强制关闭
                        try:
                            if editor_page.get_by_text("取消").first.is_visible():
                                editor_page.keyboard.press("Escape")
                                editor_page.wait_for_timeout(500)
                        except Exception:
                            pass
                    except Exception as e:
                        print(f"    [警告] 自动选择分卷异常：{e}")
                        # 异常时也要确保弹窗关闭
                        try:
                            editor_page.keyboard.press("Escape")
                            editor_page.wait_for_timeout(500)
                        except Exception:
                            pass

                # 2. 填写章节序号和标题
                print(" -> 分别填入左边的【章节序号】和右边的【主标题】...")
                
                # 番茄界面的阿拉伯小框有时候不带 placeholder，所以直接暴力提取页面上真正的第一个文字输入框
                num_input = editor_page.locator('input[type="text"]').first
                if num_input.is_visible():
                    num_input.fill(chapter_num, force=True) # 使用 force=True 强行绕过透明遮罩屏障
                
                title_input = editor_page.get_by_placeholder("请输入标题", exact=False).first
                if not title_input.is_visible():
                    title_input = editor_page.get_by_placeholder("请输入章节名", exact=False).first
                if not title_input.is_visible():
                    title_input = editor_page.locator('input[type="text"]').last
                
                if title_input.is_visible():
                    title_input.fill(chapter_title, force=True)
                    
                # 3. 填写正文内容 (防误触防双击，强制填充)
                print(" -> 开始注入长篇正文血肉...")
                editor = editor_page.locator('.ql-editor').first
                if not editor.is_visible():
                    editor = editor_page.locator('.ProseMirror').first
                if not editor.is_visible():
                    editor = editor_page.locator('[contenteditable="true"]').first
                
                if editor.is_visible():
                    injected_count = fill_editor_content(editor_page, editor, content)
                    print(f"    - 正文注入校验通过：{injected_count} 字")
                else:
                    raise RuntimeError("没找到正文输入区域，已停止发布")
                
                # 4. 点击【下一步】进行正式发布
                print(" -> 点击右上角的【下一步】准备正式拔剑发布...")
                # 排除可能还存在的新手引导的“下一步”，最后那个一定是顶部大按钮
                next_btn = editor_page.get_by_text("下一步", exact=True).last
                if next_btn.is_visible():
                    next_btn.click(force=True)
                    # 我们需要等待这些“千层饼”弹窗出现而不是用 is_visible 瞬时判断
                    
                    try:
                        # 闯关拦截 1：错别字未修改弹窗 -> 必须秒破
                        typo_submitted = click_dialog_action(
                            editor_page,
                            prompt_texts=("错别字未修改", "疑似存在错别字", "错别字，请修改后提交"),
                            action_text="提交",
                            timeout=5000,
                        )
                        if typo_submitted:
                            print("    - 触发错别字修改提示弹窗，已选择【提交】...")
                            # 等待错别字弹窗的消失动画彻底走完，防它的“取消”按钮干扰下一关
                            editor_page.wait_for_timeout(1200)
                    except Exception:
                        pass
                        
                    try:
                        # 闯关拦截 2：内容风险检测弹窗 -> 必须秒破
                        # 新版弹窗必须选择检测方式；基础检测不限次数。
                        risk_handled = click_dialog_action(
                            editor_page,
                            prompt_texts=("请选择内容检测方式",),
                            action_text="仅基础检测",
                            timeout=5000,
                        )
                        if not risk_handled:
                            # 兼容旧版风险询问弹窗。
                            risk_handled = click_dialog_action(
                                editor_page,
                                prompt_texts=("内容风险检测",),
                                action_text="取消",
                                timeout=1000,
                            )
                        if risk_handled:
                            print("    - 内容风险检测提示已处理（仅基础检测，不消耗全面检测次数）...")
                            # 等待该弹窗退场，以免截留后续的发布点击
                            editor_page.wait_for_timeout(1000)
                    except Exception:
                        pass
                        
                    # 终极发布面板 -> 这个面板往往加载极慢，一定要有充分的耐心等待
                    try:
                        publish_responses = []

                        def record_publish_response(response):
                            safe_url = response.url.split("?", 1)[0]
                            if response.request.method != "POST" or "publish_article" not in safe_url:
                                return
                            try:
                                body = response.text()[:2000]
                            except Exception:
                                body = ""
                            publish_responses.append((response.status, body))

                        editor_page.on(
                            "response",
                            record_publish_response,
                        )
                        print("    - 正在等待加载【终极发布设置】大面板...")
                        publish_btn = editor_page.get_by_role("button", name="确认发布", exact=True).first
                        try:
                            publish_btn.wait_for(state="visible", timeout=15000)
                        except Exception:
                            publish_btn = editor_page.get_by_text("确认发布", exact=True).last
                            publish_btn.wait_for(state="visible", timeout=5000)
                        
                        ai_choice_text = "是" if uses_ai else "否"
                        print(f"    - 按发布要求选择【是否使用AI：{ai_choice_text}】...")
                        if not select_ai_usage(editor_page, uses_ai=uses_ai, timeout=5000):
                            raise RuntimeError(
                                f"发布设置中未找到“是否使用AI：{ai_choice_text}”选项"
                            )
                        editor_page.wait_for_timeout(500)

                        chapter_schedule = None
                        if schedule_start is not None:
                            schedule_index = schedule_offsets.get(
                                os.path.normcase(os.path.abspath(file_path)),
                                file_index,
                            )
                            chapter_schedule = schedule_start + timedelta(
                                minutes=schedule_interval_minutes * schedule_index
                            )
                        if not configure_scheduled_publish(editor_page, chapter_schedule):
                            raise RuntimeError("未能配置定时发布选项")
                        if chapter_schedule is None:
                            print("    - 定时发布保持关闭")
                        else:
                            print(
                                "    - 已设置定时发布："
                                + chapter_schedule.strftime("%Y-%m-%d %H:%M")
                            )

                        publish_btn.click(timeout=5000)
                        for _ in range(30):
                            if publish_responses or not publish_btn.is_visible():
                                break
                            editor_page.wait_for_timeout(100)

                        if not publish_responses and publish_btn.is_visible():
                            # Final fallback requested for the stable modal:
                            # click the center of the actual button, not a
                            # viewport-wide hard-coded position.
                            box = publish_btn.bounding_box()
                            if box:
                                editor_page.mouse.click(
                                    box["x"] + box["width"] / 2,
                                    box["y"] + box["height"] / 2,
                                )
                            for _ in range(100):
                                if publish_responses or not publish_btn.is_visible():
                                    break
                                editor_page.wait_for_timeout(100)

                        if publish_responses:
                            http_status, response_body = publish_responses[-1]
                            successful, message = parse_publish_result(response_body)
                            if http_status != 200 or not successful:
                                raise RuntimeError(f"番茄拒绝发布：{message}")
                        elif publish_btn.is_visible():
                            raise RuntimeError("点击确认发布后，平台没有返回发布结果")

                        try:
                            publish_btn.wait_for(state="hidden", timeout=10000)
                        except Exception:
                            # A successful API response is authoritative even if
                            # the closing animation is slower than expected.
                            pass
                        chapter_published = True
                        print(f"  [🎇 发布成功] 第 {success_count+1} 章：'第{chapter_num}章 {chapter_title}' 已被发往全世界！")
                        success_count += 1
                        
                    except Exception as e:
                        print(f"  [警告] 最终发布未完成：{e}")
                        raise RuntimeError("最终发布未确认，停止处理并保留待发文件") from e
                else:
                    print("  未能找到'下一步'按钮！尝试降级为【一键光速存草稿】...")
                    save_btn = editor_page.get_by_text("存草稿", exact=False).first
                    if save_btn.is_visible():
                        save_btn.click()
                        print(f"  [降级保存] 第 {success_count+1} 章：已转为稳重存草稿！")
                    else:
                        raise RuntimeError("未能找到下一步或存草稿入口")
                
                page.wait_for_timeout(3000) # 等待对号保存成功消失的动画
                
                # 按照小说书名绝对隔离分类进入对应的文件夹，干净利落绝不污染！
                if external_source:
                    archive_external_chapter(file_path, volume_dir, chapter_published)
                else:
                    archive_published_chapter(file_path, volume_dir, chapter_published)
                
                # 清除开启的新页面，保证一直是一个极简的单线操作！
                if editor_page != page:
                    editor_page.close()
                
            except Exception as e:
                print(f"!!! 哎呀！处理 '第{chapter_num}章 {chapter_title}' 时碰到了暗礁: {e}")
                if not non_interactive:
                    input("请在右边弹出来的浏览器里查看究竟卡在了哪里？发现问题后按回车结束本次脚本运行。")
                break
                
            page.wait_for_timeout(1000) 
            
        print(f"\n==========================================")
        print(f"全自动爆更流程狂野结束。本次共成功为您发送了 {success_count} 个章节！")
        print(f"==========================================\n")
        
        if not non_interactive:
            input(">>> 天下武功唯快不破，按键回车键即可彻底关闭浏览器：")
        browser.close()
        return success_count == len(txt_files)

if __name__ == "__main__":
    main()
