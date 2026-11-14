# 本仓库隐私防护

`.gitignore` 只能忽略未跟踪文件，不能隐藏提交者姓名、邮箱或已发布历史。
本仓库后续提交使用不关联个人账号的身份，并检查提交和推送。

本机已启用；新克隆需要运行以下仓库级设置（不要改全局配置）：

```powershell
git config --local user.name "Fanqie Maintainer"
git config --local user.email "noreply@example.invalid"
git config --local user.useConfigOnly true
git config --local commit.gpgsign false
git config --local core.hooksPath .githooks
```

预提交检查作者、提交者和暂存文件名；预推送检查所有待发送提交的身份和文件名。
检查不读取登录状态文件，不输出私人身份或凭据。历史中仅保留三条固定的
GitHub noreply 上游身份，新提交必须使用上述匿名身份。

登录状态、真实配置、环境文件、私钥、浏览器截图和本地批次/替换任务均不得提交。
示例环境文件可以提交，但必须使用虚构值。这些检查不是完整的秘密扫描器：
不要把真实凭据硬编码进普通代码、提交消息或示例配置。

当前守卫拒绝带独立 tagger 或签名的注释标签；如需使用，应先实现匿名标签校验。
不要通过 `--no-verify`、强制暂存私密文件或恢复旧分支绕过防护，也不要镜像推送
旧仓库或推送本地隐私备份。历史重写后的其他旧克隆应重新克隆，不要合并回旧历史。
