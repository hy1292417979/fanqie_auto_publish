import os

import pytest
from datetime import datetime
from playwright.sync_api import sync_playwright
import publish_codex

from publish import (
    archive_published_chapter,
    archive_external_chapter,
    click_dialog_action,
    click_exact_book_action,
    configure_scheduled_publish,
    discover_pending_books,
    external_target_schedule_offsets,
    fill_editor_content,
    find_main_chapter_editor,
    find_existing_draft,
    find_published_chapter,
    normalize_fanqie_text,
    parse_chapter_file,
    parse_publish_result,
    remaining_external_target_files,
    select_pending_book,
    select_ai_usage,
)


@pytest.fixture()
def page():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        yield page
        browser.close()


def test_click_dialog_action_accepts_non_button_text_node(page):
    page.set_content(
        """
        <div class="mask">
          <div role="dialog" aria-modal="true" class="arco-modal plain-modal">
            <div class="arco-modal-content">检测到你还有错别字未修改，是否确定提交？</div>
            <div class="arco-modal-footer actions">
              <span onclick="window.choice = 'cancel'">取消</span>
              <div class="submit-pill" onclick="if (event.target === this) { window.choice = 'submit'; document.querySelector('.plain-modal').remove(); }">
                <span>提交</span>
              </div>
            </div>
          </div>
        </div>
        """
    )

    clicked = click_dialog_action(
        page,
        prompt_texts=("错别字未修改", "疑似存在错别字"),
        action_text="提交",
        timeout=500,
    )

    assert clicked is True
    assert page.evaluate("window.choice") == "submit"


def test_click_dialog_action_stays_inside_matching_dialog(page):
    page.set_content(
        """
        <span onclick="window.choice = 'outside'">提交</span>
        <div role="dialog">
          <p>您的文章中疑似存在错别字，请修改后提交。</p>
          <span onclick="window.choice = 'inside'; this.closest('[role=dialog]').remove()">提交</span>
        </div>
        """
    )

    assert click_dialog_action(
        page,
        prompt_texts=("疑似存在错别字",),
        action_text="提交",
        timeout=500,
    )
    assert page.evaluate("window.choice") == "inside"


def test_click_dialog_action_handles_new_risk_detection_choice(page):
    page.set_content(
        """
        <div role="dialog" aria-modal="true">
          <div>请选择内容检测方式</div>
          <button onclick="window.choice = 'basic'; this.closest('[role=dialog]').remove()">
            <span>仅基础检测</span>
          </button>
          <button onclick="window.choice = 'full'">全面检测</button>
        </div>
        """
    )

    assert click_dialog_action(
        page,
        prompt_texts=("请选择内容检测方式",),
        action_text="仅基础检测",
        timeout=500,
    )
    assert page.evaluate("window.choice") == "basic"


def test_fill_editor_content_preserves_all_paragraphs(page):
    content = "\n\n".join(f"第{i}段：风雪压山，灯火未灭。" for i in range(1, 151))
    page.set_content('<div class="ProseMirror" contenteditable="true"><p>旧草稿</p></div>')

    actual_count = fill_editor_content(page, page.locator(".ProseMirror"), content)

    expected = "".join(content.split())
    actual = "".join(page.locator(".ProseMirror").inner_text().split())
    assert actual == expected
    assert actual_count == len(expected)


def test_main_chapter_editor_ignores_later_ai_auxiliary_editors(page):
    page.set_content(
        """
        <div class="ProseMirror" contenteditable="true">章节正文</div>
        <div class="ProseMirror" contenteditable="true">人物设定</div>
        <div class="ProseMirror" contenteditable="true">故事的梗概</div>
        """
    )

    editor = find_main_chapter_editor(page)

    assert editor is not None
    assert editor.inner_text() == "章节正文"


def test_select_ai_usage_selects_yes_inside_publish_dialog(page):
    page.set_content(
        """
        <span onclick="window.choice = 'outside'">是</span>
        <div role="dialog" aria-modal="true">
          <div>发布设置</div><div>是否使用AI</div>
          <label onclick="window.choice = 'yes'"><span>是</span></label>
          <label onclick="window.choice = 'no'"><span>否</span></label>
        </div>
        """
    )

    assert select_ai_usage(page, uses_ai=True, timeout=500)
    assert page.evaluate("window.choice") == "yes"


def test_select_ai_usage_can_select_no(page):
    page.set_content(
        """
        <div role="dialog" aria-modal="true">
          <div>发布设置</div><div>是否使用AI</div>
          <label onclick="window.choice = 'yes'"><span>是</span></label>
          <label onclick="window.choice = 'no'"><span>否</span></label>
        </div>
        """
    )

    assert select_ai_usage(page, uses_ai=False, timeout=500)
    assert page.evaluate("window.choice") == "no"


def test_parse_publish_result_surfaces_daily_limit():
    success, message = parse_publish_result(
        '{"code":-1019,"data":null,"message":"提交字数超出每日上限"}'
    )
    assert success is False
    assert message == "提交字数超出每日上限"


def test_scheduled_publish_is_off_by_default(page):
    page.set_content(
        """
        <div role="dialog" aria-modal="true">
          <div>发布设置</div><div>定时发布</div>
          <button role="switch" aria-checked="false"></button>
        </div>
        """
    )

    assert configure_scheduled_publish(page, None)
    assert page.get_by_role("switch").get_attribute("aria-checked") == "false"


def test_scheduled_publish_can_be_enabled_and_filled(page):
    page.set_content(
        """
        <div role="dialog" aria-modal="true">
          <div>发布设置</div><div>定时发布</div>
          <button role="switch" aria-checked="false"
            onclick="this.setAttribute('aria-checked', 'true'); document.querySelector('#when').style.display = 'block'">
          </button>
          <input id="when" type="datetime-local" style="display:none">
        </div>
        """
    )

    scheduled = datetime(2026, 9, 11, 8, 30)
    assert configure_scheduled_publish(page, scheduled)
    assert page.get_by_role("switch").get_attribute("aria-checked") == "true"
    assert page.locator("#when").input_value() == "2026-09-11T08:30"


def test_failed_publish_is_not_archived(tmp_path):
    source = tmp_path / "chapters" / "荒笛" / "019_第19章·后山雪.txt"
    source.parent.mkdir(parents=True)
    source.write_text("仍需重试", encoding="utf-8")

    with pytest.raises(RuntimeError, match="尚未确认发布"):
        archive_published_chapter(source, tmp_path / "uploaded" / "荒笛", published=False)

    assert source.exists()
    assert not (tmp_path / "uploaded" / "荒笛" / source.name).exists()


def test_existing_draft_is_found_in_draft_box(page):
    page.set_content(
        """
        <button onclick="document.querySelector('#drafts').style.display = 'block'">草稿箱</button>
        <div id="drafts" style="display:none">
          <div class="chapter-row">第19章 后山雪 <button>编辑</button></div>
          <div class="chapter-row">第20章 复验 <button>编辑</button></div>
        </div>
        """
    )

    row = find_existing_draft(page, "19", "·后山雪", timeout=500)
    assert row is not None
    assert "第19章 后山雪" in row.inner_text()


def test_published_chapter_search_is_scoped_to_chapter_tab(page):
    page.set_content(
        """
        <button onclick="document.querySelector('#published').style.display='block'; document.querySelector('#drafts').style.display='none'">章节管理</button>
        <button onclick="document.querySelector('#drafts').style.display='block'; document.querySelector('#published').style.display='none'">草稿箱</button>
        <table id="published" style="display:none"><tr><td>第2章 家里的药锅</td><td><a class="link">编辑</a></td></tr></table>
        <table id="drafts"><tr><td>第2章 家里的药锅</td><td>草稿</td></tr></table>
        """
    )

    row = find_published_chapter(page, "2", "家里的药锅", timeout=500)
    assert row is not None
    assert row.locator("a.link").count() == 1


def test_published_chapter_search_scrolls_virtual_list(page):
    page.set_content(
        """
        <button>章节管理</button><button>草稿箱</button>
        <div id="chapter-scroll" style="height:80px; overflow:auto">
          <div style="height:800px">
            <table><tbody id="rows"><tr><td>第18章 旧话</td></tr></tbody></table>
          </div>
        </div>
        <script>
          const chapterScroll = document.querySelector('#chapter-scroll');
          chapterScroll.addEventListener('scroll', () => {
            if (chapterScroll.scrollTop > 500) {
              document.querySelector('#rows').innerHTML =
                '<tr><td>第1章 封街</td><td><a class="link">编辑</a></td></tr>';
            }
          });
        </script>
        """
    )

    row = find_published_chapter(page, "1", "封街", timeout=500)

    assert row is not None
    assert "第1章 封街" in row.inner_text()


def test_published_chapter_search_follows_pagination(page):
    page.set_content(
        """
        <button>章节管理</button><button>草稿箱</button>
        <table><tbody id="rows"><tr><td>第21章 封线</td></tr></tbody></table>
        <div class="arco-table-pagination">
          <li class="arco-pagination-item arco-pagination-item-active"
              aria-label="第 1 页" aria-current="true">1</li>
          <li class="arco-pagination-item" aria-label="第 2 页">2</li>
          <li id="next" class="arco-pagination-item" aria-label="下一页">下一页</li>
        </div>
        <script>
          document.querySelector('#next').addEventListener('click', () => {
            document.querySelector('#rows').innerHTML =
              '<tr><td>第1章 封街</td><td><a class="link">编辑</a></td></tr>';
            document.querySelector('[aria-current="true"]').removeAttribute('aria-current');
            document.querySelector('[aria-label="第 2 页"]').setAttribute('aria-current', 'true');
            document.querySelector('#next').classList.add('arco-pagination-item-disabled');
          });
        </script>
        """
    )

    row = find_published_chapter(page, "1", "封街", timeout=500)

    assert row is not None
    assert "第1章 封街" in row.inner_text()


def test_codex_entrypoint_maps_user_choices(monkeypatch):
    captured = {}

    def fake_publish(**kwargs):
        captured.update(kwargs)
        return True

    monkeypatch.setattr(publish_codex.publish, "main", fake_publish)
    exit_code = publish_codex.main(
        [
            "--count", "3",
            "--ai", "no",
            "--schedule", "2026-09-11 08:30",
            "--interval", "90",
        ]
    )

    assert exit_code == 0
    assert captured["publish_count_choice"] == 3
    assert captured["uses_ai"] is False
    assert captured["schedule_choice"] == "2026-09-11 08:30"
    assert captured["schedule_interval_choice"] == 90
    assert captured["non_interactive"] is True


def test_parse_chapter_delivery_filename_and_heading(tmp_path):
    path = tmp_path / "chapter-002.txt"
    path.write_text("第三章 章号错误\n正文", encoding="utf-8")

    with pytest.raises(RuntimeError, match="章节号不一致"):
        parse_chapter_file(path)

    path.write_text("第二章 家里的药锅\n第一段\n第二段", encoding="utf-8")
    number, title, content = parse_chapter_file(path)
    assert number == "2"
    assert title == "家里的药锅"
    assert content == "第一段\n第二段"


def test_parse_chapter_removes_heading_blank_lines_and_all_spaces(tmp_path):
    path = tmp_path / "chapter-002.txt"
    path.write_text(
        "第二章 家 里的药锅\n\n　顾 清\t和 正蹲在院里。\n   \n盆里的水 是蓝的。\n",
        encoding="utf-8",
    )

    number, title, content = parse_chapter_file(path)

    assert number == "2"
    assert title == "家里的药锅"
    assert content == "顾清和正蹲在院里。\n盆里的水是蓝的。"
    assert normalize_fanqie_text(["甲 乙", "\t", "　丙"]) == "甲乙\n丙"
    assert path.read_text(encoding="utf-8").startswith("第二章 家 里的药锅\n\n")


def test_external_archive_preserves_source(tmp_path):
    source = tmp_path / "delivery" / "chapter-002.txt"
    source.parent.mkdir()
    source.write_text("第二章 家里的药锅\n正文", encoding="utf-8")

    destination = archive_external_chapter(source, tmp_path / "uploaded", published=True)

    assert source.exists()
    assert open(destination, encoding="utf-8").read() == source.read_text(encoding="utf-8")


def test_external_resume_stays_inside_requested_prefix(tmp_path):
    source = tmp_path / "delivery"
    source.mkdir()
    for number in range(1, 5):
        (source / f"chapter-{number:03}.txt").write_text(
            f"第{number}章 标题{number}\n正文", encoding="utf-8"
        )
    archived = tmp_path / "uploaded" / "剑照来生"
    archived.mkdir(parents=True)
    (archived / "chapter-001.txt").write_text("成功归档", encoding="utf-8")

    remaining = remaining_external_target_files(
        source, "剑照来生", 3, uploaded_dir=tmp_path / "uploaded"
    )

    assert [os.path.basename(path) for path in remaining] == [
        "chapter-002.txt",
        "chapter-003.txt",
    ]

    offsets = external_target_schedule_offsets(source, 3)
    assert offsets[os.path.normcase(os.path.abspath(remaining[0]))] == 1
    assert offsets[os.path.normcase(os.path.abspath(remaining[1]))] == 2


def test_select_pending_book_prefers_exact_name(tmp_path):
    for name in ("荒笛", "剑照来生"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "chapter-001.txt").write_text("第1章 开始\n正文", encoding="utf-8")

    books = discover_pending_books(tmp_path)
    selected = select_pending_book(books, book_name="剑照来生", book_choice=1)
    assert selected[0] == "剑照来生"


def test_exact_book_action_never_falls_back_to_other_book(page):
    page.set_content(
        """
        <section><h2>荒笛</h2><button onclick="window.clicked='荒笛'">章节管理</button></section>
        <section><h2>剑照来生</h2><button onclick="window.clicked='剑照来生'">章节管理</button></section>
        """
    )

    assert click_exact_book_action(page, "剑照来生", timeout=500)
    assert page.evaluate("window.clicked") == "剑照来生"

    page.evaluate("window.clicked = null")
    with pytest.raises(RuntimeError, match="不存在的书"):
        click_exact_book_action(page, "不存在的书", timeout=100)
    assert page.evaluate("window.clicked") is None
