# Fanqie Auto Publish

这是一套用于番茄作家后台的本地工具。把待发章节放在本机，选定作品和篇数后，由工具把内容录入编辑器并提交。仓库同时提供窗口界面和命令行；它不是番茄官方客户端，也不代写正文。

## 能做什么

| 入口 | 用途 |
| --- | --- |
| `main_webview.py` | 打开图形界面，选择待发目录、归档目录、作品、篇数和卷号，查看执行日志。 |
| `publish.py` | 交互式发布。默认从 `chapters/作品名/` 找待发章节。 |
| `publish_codex.py` | 显式指定书名、目录、篇数和发布时间，适合脚本调用；另有新建作品和替换单章两个子命令。 |
| `login.py` | 在浏览器打开作家后台，由你自行完成登录。登录状态只在本机保留。 |

默认待发目录按作品分文件夹，每个章节独立存为 UTF-8 的 `.txt`。首行用带章号的题头（例如 `第001章 初见`），后面是正文。命令行也支持用 `--source-dir` 指定项目外的章节目录；该模式保留外部源文件，并为确认成功的章节生成归档。不要把未确认或失败的章节算成已发布；重试前先查看作家后台的草稿、待发布或已发布列表。

## 安装与打开

要求本机可用 Python 3 和浏览器登录番茄作家后台。下列命令在仓库目录执行：

```powershell
python -m pip install -r requirements.txt
python -m playwright install chromium
python main_webview.py
```

不用图形界面时，先运行 `python login.py` 完成登录，再用 `python publish.py` 交互操作。平台登录过期需要重新登录。图形窗口选择的待发、归档目录由本机配置保存，不要把运行生成的配置或登录状态提交到 Git。

## 命令行

先看参数帮助；这些帮助命令不会提交章节：

```powershell
python publish_codex.py --help
python publish_codex.py create-book --help
python publish_codex.py replace-chapter --help
```

以下是**实际提交**命令的用法。执行前把占位名称改成作家后台已有书名，核对章号、篇数和内容，并按实际情况选择 `--ai yes` 或 `--ai no`：

```powershell
python publish_codex.py --book "后台完整书名" --source-dir ".\待发章节" --count 1 --ai no
```

- 不提供 `--schedule` 时不启用定时。`--schedule "YYYY-MM-DD HH:MM"` 设置第一章的本地时间，`--interval` 是后续章节之间的分钟数，默认 60。
- `--volume` 可指定卷号，不填保留当前卷。优先用准确的 `--book`，避免按序号选错书。
- `create-book` 是新建作品，不是创建本地目录。需要书名、封面、UTF-8 简介、频道和标签，可先用帮助查看字段。
- `replace-chapter` 按书名和本地章文件定位一章，可能修改已发布正文。只在确实要替换时使用，先备份对应原文，成功与否以后台状态为准。

## 核验范围

可以先跑 `python -m unittest discover -s tests` 做本地检查。参数帮助和本地测试不代表真实账号已经登录，也不代表某本书已经发布；作家后台的页面或提示变化时，请保留源文件，核对执行日志和后台状态之后再操作。
