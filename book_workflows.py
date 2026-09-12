"""Guarded Fanqie workflows for creating books and replacing chapters."""

import os
import time
from dataclasses import dataclass
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright

import publish


CREATE_BOOK_URL = "https://fanqienovel.com/main/writer/create?enter_from=book_manage"


@dataclass(frozen=True)
class BookSpec:
    name: str
    cover_path: str
    synopsis: str
    sign_mode: str = "serial"
    audience: str = "female"
    reading_tags: tuple = ()
    content_tags: tuple = ()
    protagonists: tuple = ()


def load_synopsis(path):
    with open(path, "r", encoding="utf-8") as synopsis_file:
        text = synopsis_file.read().strip()
    if "书籍简介" in text:
        text = text.split("书籍简介", 1)[1].strip()
    if not 50 <= len(text) <= 500:
        raise RuntimeError(f"作品简介必须为50-500字，当前为{len(text)}字")
    return text


def _visible_exact(page, text):
    locator = page.get_by_text(text, exact=True)
    visible = []
    for index in range(locator.count()):
        candidate = locator.nth(index)
        try:
            if candidate.is_visible():
                visible.append(candidate)
        except Exception:
            continue
    return visible


def book_exists(page, book_name):
    return len(_visible_exact(page, book_name)) == 1


def _dismiss_sign_mode_guide(page):
    button = publish._first_visible(page.get_by_role("button", name="知道了", exact=True))
    if button is not None:
        button.click(timeout=5000)
        page.wait_for_timeout(300)


def _choose_tag_dialog(page, heading, tags):
    field_id = "selectRow" if heading == "阅读标签" else "activitySelectRow"
    select = publish._first_visible(page.locator(f"#{field_id} .select-view"))
    if select is None:
        raise RuntimeError(f"未找到{heading}选择入口")
    select.click(timeout=5000)
    page.wait_for_timeout(300)

    dialog = publish._visible_dialog_with_prompt(page, (heading,))
    if dialog is None:
        raise RuntimeError(f"{heading}对话框未出现")
    for tag in tags:
        matches = dialog.get_by_text(tag, exact=True)
        tag_button = publish._first_visible(matches)
        if tag_button is None:
            raise RuntimeError(f"{heading}中没有标签“{tag}”")
        tag_button.click(timeout=3000)
        page.wait_for_timeout(100)

    confirm = publish._visible_action(dialog, "确认")
    if confirm is None:
        raise RuntimeError(f"{heading}对话框没有确认按钮")
    confirm.click(timeout=5000)
    page.wait_for_timeout(300)


def _upload_cover(page, cover_path):
    if not os.path.isfile(cover_path):
        raise RuntimeError(f"封面文件不存在：{cover_path}")
    if os.path.getsize(cover_path) > 5 * 1024 * 1024:
        raise RuntimeError("封面文件超过平台5MB限制")

    page.get_by_role("button", name="选择封面", exact=True).click(timeout=5000)
    file_input = page.locator('input[type="file"][accept*="image"]')
    file_input.wait_for(state="attached", timeout=5000)
    file_input.set_input_files(cover_path)
    page.wait_for_timeout(2500)

    dialog = publish._visible_dialog_with_prompt(page, ("本地上传", "封面格式"))
    if dialog is None:
        raise RuntimeError("上传封面对话框未出现")
    confirm = publish._visible_action(dialog, "确定")
    if confirm is None:
        raise RuntimeError("上传封面对话框没有确定按钮")
    confirm.click(timeout=5000)
    page.wait_for_timeout(1000)


def _validate_book_spec(spec):
    if not 1 <= len(spec.name) <= 15:
        raise RuntimeError("书名必须为1-15个字符")
    if spec.sign_mode not in ("serial", "complete"):
        raise RuntimeError("签约模式必须是serial或complete")
    if spec.audience not in ("male", "female"):
        raise RuntimeError("目标读者必须是male或female")
    if not 50 <= len(spec.synopsis) <= 500:
        raise RuntimeError("作品简介必须为50-500字")
    if len(spec.protagonists) > 2:
        raise RuntimeError("主角名最多两个")
    if any(not 1 <= len(name) <= 5 for name in spec.protagonists):
        raise RuntimeError("每个主角名必须为1-5个字符")
    if not spec.reading_tags:
        raise RuntimeError("至少需要一个阅读标签")


def create_book(spec, state_file=publish.STATE_FILE, headless=False):
    """Create a new Fanqie book and verify it by exact title on book manage."""
    _validate_book_spec(spec)
    if not os.path.isfile(state_file):
        raise RuntimeError(f"登录状态文件不存在：{state_file}")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        context = browser.new_context(storage_state=state_file)
        page = context.new_page()
        try:
            page.goto(publish.BOOK_MANAGE_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
            if book_exists(page, spec.name):
                return "exists"

            page.goto(CREATE_BOOK_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
            _dismiss_sign_mode_guide(page)

            page.get_by_placeholder("请输入作品名称").fill(spec.name)
            sign_text = "连载模式" if spec.sign_mode == "serial" else "完本模式"
            sign_label = page.locator("label").filter(has_text=sign_text).first
            sign_label.click(timeout=5000)
            audience_text = "男频" if spec.audience == "male" else "女频"
            page.get_by_text(audience_text, exact=True).click(timeout=5000)

            _upload_cover(page, spec.cover_path)
            _choose_tag_dialog(page, "阅读标签", spec.reading_tags)
            if spec.content_tags:
                _choose_tag_dialog(page, "内容标签", spec.content_tags)

            protagonist_inputs = [
                page.get_by_placeholder("请输入主角名1"),
                page.get_by_placeholder("请输入主角名2"),
            ]
            for field, name in zip(protagonist_inputs, spec.protagonists):
                field.fill(name)
            page.get_by_placeholder("请输入50-500字以内的作品简介", exact=False).fill(
                spec.synopsis
            )

            create_responses = []

            def record_response(response):
                if response.request.method != "POST":
                    return
                safe_url = response.url.split("?", 1)[0]
                if "book" not in safe_url and "novel" not in safe_url:
                    return
                try:
                    body = response.text()[:2000]
                except Exception:
                    body = ""
                create_responses.append((response.status, safe_url, body))

            page.on("response", record_response)
            page.get_by_role("button", name="立即创建", exact=True).click(timeout=5000)

            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if "book-manage" in page.url:
                    break
                if book_exists(page, spec.name):
                    break
                page.wait_for_timeout(300)

            page.goto(publish.BOOK_MANAGE_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3500)
            if not book_exists(page, spec.name):
                visible_message = "；".join(
                    text for text in page.locator("body").inner_text().splitlines()
                    if "失败" in text or "错误" in text or "请选择" in text
                )
                if not visible_message and create_responses:
                    _, _, body = create_responses[-1]
                    _, visible_message = publish.parse_publish_result(body)
                raise RuntimeError(visible_message or "创建后未在作品管理中找到新书")
            return "created"
        finally:
            browser.close()


def _find_final_action(page, timeout=20000):
    deadline = time.monotonic() + timeout / 1000
    labels = ("确认修改", "提交修改", "确认提交", "确认发布")
    while time.monotonic() < deadline:
        for label in labels:
            action = publish._first_visible(
                page.get_by_role("button", name=label, exact=True)
            )
            if action is None:
                action = publish._first_visible(page.get_by_text(label, exact=True))
            if action is not None:
                return action
        page.wait_for_timeout(150)
    return None


def _parse_submission_responses(responses):
    failures = []
    for status, url, body in reversed(responses):
        success, message = publish.parse_publish_result(body)
        if status == 200 and success:
            return True, message, url
        if body:
            failures.append(message)
    return False, failures[0] if failures else "平台没有返回可识别的提交结果", ""


def replace_chapter(
    book_name,
    chapter_file,
    uses_ai=True,
    state_file=publish.STATE_FILE,
    headless=False,
):
    """Replace one published chapter after exact book/number/title checks."""
    if not book_name:
        raise RuntimeError("替换章节必须提供完整书名")
    chapter_file = os.path.abspath(os.fspath(chapter_file))
    if not os.path.isfile(chapter_file):
        raise RuntimeError(f"章节文件不存在：{chapter_file}")
    if not os.path.isfile(state_file):
        raise RuntimeError(f"登录状态文件不存在：{state_file}")
    chapter_num, chapter_title, content = publish.parse_chapter_file(chapter_file)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        context = browser.new_context(storage_state=state_file)
        page = context.new_page()
        try:
            page.goto(publish.BOOK_MANAGE_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
            publish.click_exact_book_action(
                page, book_name, action_text="章节管理", timeout=8000
            )
            page.wait_for_timeout(3000)

            tip = publish._first_visible(page.get_by_text("我知道了", exact=True))
            if tip is not None:
                tip.click(timeout=3000)
                page.wait_for_timeout(300)

            row = publish.find_published_chapter(
                page, chapter_num, chapter_title, timeout=5000
            )
            if row is None:
                raise RuntimeError(
                    f"作品《{book_name}》的已发布列表中未找到"
                    f"第{chapter_num}章《{chapter_title}》"
                )
            online_mapping = " ".join(row.inner_text().split())

            edit_link = publish._first_visible(
                row.locator('a[href*="/publish/"]')
            )
            if edit_link is None:
                edit_link = publish._first_visible(row.locator("a.link"))
            if edit_link is None:
                raise RuntimeError("目标已发布章节没有编辑入口")
            edit_href = edit_link.get_attribute("href")
            if not edit_href:
                raise RuntimeError("目标已发布章节的编辑入口无地址")
            page.goto(
                urljoin(page.url, edit_href),
                wait_until="domcontentloaded",
                timeout=60000,
            )
            page.wait_for_timeout(3000)

            title_input = publish._first_visible(
                page.get_by_placeholder("请输入标题", exact=False)
            )
            if title_input is None:
                title_input = publish._first_visible(
                    page.get_by_placeholder("请输入章节名", exact=False)
                )
            if title_input is None:
                raise RuntimeError("编辑页没有章节标题输入框")
            online_title = title_input.input_value().strip()
            if online_title != chapter_title:
                raise RuntimeError(
                    f"线上标题《{online_title}》与本地标题《{chapter_title}》不一致"
                )

            editor = publish.find_main_chapter_editor(page)
            if editor is None:
                raise RuntimeError("编辑页没有正文输入区域")

            title_input.fill(chapter_title, force=True)
            injected_count = publish.fill_editor_content(page, editor, content)

            submission_responses = []

            def record_submission(response):
                safe_url = response.url.split("?", 1)[0]
                if response.request.method != "POST":
                    return
                if not any(
                    token in safe_url
                    for token in ("publish_article", "update_article", "modify_article")
                ):
                    return
                try:
                    body = response.text()[:2000]
                except Exception:
                    body = ""
                submission_responses.append((response.status, safe_url, body))

            page.on("response", record_submission)
            next_button = publish._first_visible(page.get_by_text("下一步", exact=True))
            if next_button is None:
                raise RuntimeError("编辑页没有下一步按钮")
            next_button.click(force=True, timeout=5000)

            if publish.click_dialog_action(
                page,
                prompt_texts=("错别字未修改", "疑似存在错别字", "错别字，请修改后提交"),
                action_text="提交",
                timeout=5000,
            ):
                page.wait_for_timeout(1000)
            risk_handled = publish.click_dialog_action(
                page,
                prompt_texts=("请选择内容检测方式",),
                action_text="仅基础检测",
                timeout=5000,
            )
            if not risk_handled:
                publish.click_dialog_action(
                    page,
                    prompt_texts=("内容风险检测",),
                    action_text="取消",
                    timeout=1000,
                )

            final_action = _find_final_action(page, timeout=20000)
            if final_action is None:
                raise RuntimeError("替换流程没有出现最终确认按钮")
            ai_dialog = publish._visible_dialog_with_prompt(
                page, ("发布设置", "是否使用AI")
            )
            if ai_dialog is not None:
                if not publish.select_ai_usage(page, uses_ai=uses_ai, timeout=5000):
                    raise RuntimeError("替换设置中未能选择是否使用AI")
            # Discard autosave responses emitted before final confirmation.
            page.wait_for_timeout(500)
            submission_responses.clear()
            final_action.click(timeout=5000)

            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not submission_responses:
                page.wait_for_timeout(150)
            success, message, response_url = _parse_submission_responses(
                submission_responses
            )
            if not success:
                raise RuntimeError(f"番茄拒绝替换：{message}")

            return {
                "book": book_name,
                "chapter": int(chapter_num),
                "title": chapter_title,
                "characters": injected_count,
                "online_mapping": online_mapping,
                "response_url": response_url,
            }
        finally:
            browser.close()
