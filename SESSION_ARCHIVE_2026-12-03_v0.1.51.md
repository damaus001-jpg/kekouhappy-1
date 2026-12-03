# 8070 项目存档 · v0.1.51 · 2026-12-03

本次在 v0.1.50 基础上递增至 **v0.1.51**（版本规则：跳过含数字“4”的版本）。**本版已打包安装包**（2026-12-03 构建）：`releases/皮卡丘手机工作台-0.1.51-安装.exe`，204,359,643 字节，SHA256 `cf373dc85e57bf2ab680f28f684ae832f032257c11d8c017f23d4f46fda761ca`；上一版正式包为 v0.1.50（旧包 3 个文件已按用户确认删除，releases 仅保留本版交付包及配套 `.sha256`/`.json`）。本机 D 盘已由用户手动运行安装包覆盖升级，注册表 `HKCU\Software\PhoneWorkbench8070` Version 与卸载表 DisplayVersion 均为 **0.1.51**，D 盘 `VERSION` 文件与页面版本显示均为 v0.1.51。根目录 `VERSION`、`tools/PACKAGING_8070.md` 跟随源码版本 **v0.1.51**。

## 本版源码变更（v0.1.50 之后）

### 上墙合并修复（用户于 12-02/12-03 实机发现并确认）
- **重复上墙**：`message_ledger.append_verified_window` 合并前插段若包含墙上已有消息（key 相同），拒绝合并并挂起核对，重复气泡不再前插上墙；新增 `window_overlaps` 辅助判定“窗口与历史是否脱节”。
- **草稿误上墙**：`reading_progress.visible_messages` 不再把 `Message, 文字…` caption（输入框草稿/链接预览）伪装成消息上墙（原测试更新为 `test_composer_draft_is_not_walled*`）。
- **回复引用块误上墙**：`sms_collect.parse_records` 过滤 `Reply Preview, …` / `Reply, …` 引用块，不再解析为消息。
- **脱节补齐重试**：`foreground_reader` 新增 `fill_retries` 字段；快速上墙后或墙上与手机窗口完全脱节（无重叠 key）时，完整读取按 5s→10s→15s 退避重试（封顶 3 次），对齐成功即停；保留原“未确认窗口一次扩展重试后转尾读等待”行为（相关测试保持通过）。
- **时间戳归一化**：`message_ledger.normalize_time` 比较时忽略窄空格/方向标记等不可见字符差异（新增测试）。
- **阅读区与墙上同源**：`workspace_service._save_visible_capture` 未确认窗口不再顶进阅读区，阅读区与墙都显示已确认历史，补齐对齐后一起更新（用户指定；`test_foreground_unconfirmed` 两测试同步更新）。

### 自动发送自愈
- **上下文菜单遮挡**：`native_workspace.compose_toolbar` 底部扫描读到 `Dismiss context menu, Button` 时，通过 `perform_press` 自动点掉菜单再重试（设备 03/14 均曾因菜单遮挡导致连续失败）。
- 焦点跑偏恢复（v0.1.50 已含空 caption 锁定 MobileSMS 重试）保留；本轮 `native_foreground.ensure_audit_focus` 在 auto_read 前先做空读探测并锁定恢复。

### 任务列表界面（用户指定）
- 展开任务不再逐条展示号码明细表（保留汇总、设备进度、导出与操作按钮）；
- 修复“收起后详情行不消失、堆到列表顶部”的 bug（`seenExpanded` 独立跟踪）；
- 任务列表按创建日期倒序（最新在最上），`sms_tasks.daily_summary` 排序调整。

### 诊断与数据修复（D 盘运行数据）
- 任务「短信任务 2026-12-02-08-28」误取消的 197 条号码恢复为排队并回到“已暂停”，用户点「全部开始」后完成：291 成功 / 3 失败 / 1 跳过（02 号 3 个失败为人工操作冲突，待重发）。
- 任务「短信任务 2026-12-02-21-51」：14 号设备连续 5 个号码因 Dismiss context menu 遮挡失败，任务判 failed；已由本版自愈修复，剩余号码待用户重发。
- 02 号粘贴授权：iOS 设置 → Messages → Paste from Other Apps → Allow（设备侧一次性设置，用户已操作）。
- 03 号 2197 会话墙数据清理误上墙的草稿/引用块并补入手机最新 5 条（当前 18 条与手机一致）。
- USB 断连监看：`tools/usb_watch.ps1`（v0.1.50 已入库）发现 11-24 苹果服务主动弹出设备、11-18 WudfRd 驱动失败等历史线索；监看结论待后续会话继续。

## 打包与验收

- 全新 stage `8070-0.1.51-20261203-070805`、`--host-only`；报告 `project=8070`、`pikachu_host_only=true`、`runtime_data_bundled=false`、payload_files 17879，清单核对无业务数据/凭据。
- 隔离检查通过：零设备工作台、签名 200/未签名 403、未授权启停拒绝、直接 dashboard 拒绝、页面版本 v0.1.51、新建短信入口正常。
- 回归：全量 665 项中仅 2 个既有裂缝（`test_device_reboot` AST 提取、`test_foreground_reader.tail_reread_yesterday` 断言），HEAD 原版即可复现，与本轮无关；其余全过（含本轮新增/更新的 message_ledger、reading_progress、foreground_unconfirmed 测试）。
- 中英文安装/卸载验证未在本机自动执行（验证器按规范拒绝覆盖现存安装）；本机由用户手动运行安装包覆盖升级成功，注册表与文件版本已核验一致。
- 客户端设备列表下方版本显示同步更新为 v0.1.51（跟随最后打包安装包）。

## 遗留

1. 两个既有测试裂缝（device_reboot AST 提取、foreground_reader yesterday 断言）未修。
2. 任务 21-51 的 14 号剩余号码、任务 08-28 的 02 号 3 个失败号码待用户重发验收。
3. “自动发送在用户操作时自动让路”仍未实现（用户选定仅手动暂停开关；v0.1.50 已提供右键暂停/继续）。
4. USB 断连“总有那么两台自己断开”根因仍在观察，未抓到新一轮现场。
5. 皮卡丘宿主（Electron 渲染进程 OOM，Exit Code -536870904）偶发一次，用户选择暂不处理。
6. 待解IM/待换卡/暂停黄色与新上墙合并逻辑的长期实机表现待用户持续使用确认。
7. 本轮已推送远端（普通推送，非强推）：master v0.1.51（提交 `e718a49`、`728c189`）与标签 v0.1.51。
