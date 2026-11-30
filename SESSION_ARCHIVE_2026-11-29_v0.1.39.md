# 8070 项目存档 · v0.1.39 · 2026-11-29

本次在 v0.1.38 基础上递增至 **v0.1.39**（版本规则：跳过含数字“4”的版本）。**本版已打包安装包**（2026-11-30 构建）：`releases/皮卡丘手机工作台-0.1.39-安装.exe`，204,299,048 字节，SHA256 `493164e6febbbe0f294cb0a23c3cf2790e015d3457fa35482be02d5d05bfc1f0`；上一版正式包为 v0.1.38。本机 D 盘已热更新 v0.1.39 合并源码并重启验证。客户端设备列表下方版本显示按约定跟随最后打包的安装包版本，已同步为 **v0.1.39**；根目录 `VERSION`、README、`tools/PACKAGING_8070.md` 跟随源码版本 **v0.1.39**。

## 本版源码变更

### 气泡日期锚定与动态渲染
- `bubble_records.py`：相对日期分隔条（Today/Yesterday/周四等）在采集时锚定为绝对日期；新增 `anchor_saved_messages` 历史回填（按保存日期锚定，过期“Today”按后组日期修正）。
- `message_archive.py`：读取已保存记录时自动回填绝对日期。
- `web/workspace.js`：有绝对日期时按“今天/昨天/x月x日”动态渲染；合并时新读到的日期字段优先，不再用旧“今天”压住新标签。
- 修复设备 6 等会话里“今天 10:26”冻结两天的显示错误；新增 `test_bubble_dates.py`（16 项）。

### 短信任务底部工具条修复（设备 10/11/18 无法自动发送）
- 根因：这三台设备的 AX 审计焦点停在 SpringBoard 状态栏，反向底部扫描读不到任何元素；既有恢复函数 `lock_sms_audit_target` 因 pymobiledevice3 属性名改为 `_lockdown` 而一直静默失败。
- `native_foreground.py`：锁定函数兼容 `lockdown`/`_lockdown` 两种属性名。
- `native_workspace.py`：`compose_toolbar` 在底部扫描空读或只见状态栏时自动锁定 MobileSMS 目标并重试。
- 实机效果：今天定时任务在设备 10/11/18 从全部失败恢复为自动发送（该任务最终 166 条确认、1 条结果不明跳过）。

### 新会话快速上墙（进入会话识别提速）
- `ax_conversation.py`：新增 `quick_capture`——新会话只做一次底部快读（元素静默窗口 0.6s→0.25s、单元素确认 2s→1.5s），失败自动回退完整两遍读取。
- `foreground_reader.py`：无历史的新会话自动走 quick 路径，上墙后 5 秒内后台自动补完整读取。
- `foreground_ax_session.py`：会话打开不再无条件锁定审计目标，仅在 probe 观察到状态栏时按需锁定（省去 OsTrace ≤2.5 秒）。
- `web/foreground.js`：号码识别成功后立即开始读取（去掉 300ms 等待）。
- 目的：用户回完消息切走前，两个气泡已上墙；完整历史稍后自动补齐。

### 设备列表下方“今日发送 / 今日回复”统计
- 新增 `daily_stats.py` 与 `GET /api/daily-stats`：今日发送 = 今日发送成功（定时+非定时）的号码去重；今日回复 = 其中墙上已有对方回复的号码（口径 A，用户确认）。
- 页面在设备列表下方 50px 处显示两行数值与“刷新统计”按钮；`test_daily_stats.py`（4 项）。

### 测试裂缝修复
- `test_outgoing_receipts.cjs`：补 `window:{}` 环境，全绿。
- `test_foreground_reader.py`：按 probe/tick 新流程更新 10 个失败点，18 项全绿。
- `test_native_workspace.py`/`test_native_foreground.py`：新增 compose_toolbar 锁定重试与 `_lockdown` 兼容测试。

## 验证

- Python 相关回归全部通过（前台读取 18 项、气泡日期 16 项、每日统计 4 项、原生工作台/前台 28 项、仪表盘 13 项及消息账本等批次）。
- 浏览器测试通过：`test_outgoing_receipts.cjs`、`test_reading_dates.cjs`、`test_reading_stability.cjs`。
- D 盘运行接口实测：`/api/daily-stats` 返回今日发送 280、今日回复 16（随墙上读取增长）；设备 10/11/18 自动发送恢复正常。
- 未操作真实手机发送之外的读取均已由用户在实机上体验确认（速度验证待用户实测）。

## 打包记录（2026-11-30）

- 全新 stage `8070-0.1.39-20261130-053919` + `--host-only`，离线自检通过（Python 3.13.15、Node 运行时、隔离导入、零设备工作台内容核对）。
- 产出：`releases/皮卡丘手机工作台-0.1.39-安装.exe`（204,299,048 字节）、配套 `.sha256` 与 `.json`（payload_files 17879）。
- 中英文安装/卸载验证未在本机执行：验证器检测到现存 8070 安装后按规范停止（“Existing 8070 installation: refusing to replace its registration”），由用户在新电脑手动安装验收。
- 客户端设备列表下方版本显示同步更新为 v0.1.39（跟随最后打包安装包）。

## 遗留

1. `test_foreground_sync.cjs` 为改动前已存在的第三条测试裂缝（已在 HEAD 原版复现），本次未修，留待下一轮。
2. 新会话快速上墙的实际体验需用户实机确认。
3. 今日回复统计只覆盖已读取上墙的回复；回复滞后属于固有口径误差，用户已知晓。
4. 本版安装包未在本机做中英文安装/卸载验证（有现存安装），需用户在新电脑手动安装验收。
5. 用户于本次交付指示：画面 30 秒超时从遗留清单摘除，不再列为未解决项。
6. 本轮已强推远端：master v0.1.39 与标签 v0.1.39；按用户指示摘除“画面 30 秒超时”遗留项的文档修正以同一版本跟进提交。
