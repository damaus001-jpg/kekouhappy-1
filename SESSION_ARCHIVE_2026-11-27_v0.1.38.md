# 8070 项目存档 · v0.1.38 · 2026-11-27

本次在 v0.1.37 基础上递增至 **v0.1.38**（版本规则：跳过含数字“4”的版本）。**本版未打包安装包**：最新正式安装包仍为 v0.1.36；v0.1.38 合并源码已热更新到本机 D 盘安装版并重启验证。客户端设备列表下方版本显示按约定跟随最后打包的安装包版本：存档时为 v0.1.36，本次交付随后打包 v0.1.38 时同步更新为 **v0.1.38**（构建自检要求页面版本与 stage VERSION 一致）；根目录 `VERSION`、README、`tools/PACKAGING_8070.md` 跟随源码版本 **v0.1.38**。

## 本版源码变更

### 短信任务暂停/继续（任务级 + 设备级）

- `sms_tasks.py`：新增 `pause`/`resume_paused`（任务级）与 `pause_device`/`resume_device`/`cancel_device`（设备级）；暂停状态随任务文件持久化，重启后台后保持；`cancel`/`pause` 仅对当前运行任务置 halt，避免打断其它任务；`resume_paused` 只继续排队号码，失败号码保持失败（“重发失败号码”单独处理），结果不明号码保持跳过且不重发；`_load` 同时恢复 running 与 paused 状态的崩溃现场。
- `dashboard.py`：`/pause` 接口；`/resume`、`/cancel` 支持 `{device}` 设备级操作；继续操作仅校验仍有排队号码的设备。
- `web/dashboard.js`：任务级按钮“全部暂停/全部开始/全部取消”，设备级按钮“本机暂停/本机开始/本机取消”；任务详情设备列表按设备号从小到大排序；任务列表 3 秒刷新改为原位更新——行复用、详情数据不变不重建、滚动位置与状态筛选保持（修复刷新时跳回顶部、筛选被重置的问题）。
- 数据处置：本机运行中的短信任务 `bd8a6c5b…` 在后台关闭期间被安全置为 paused（在途一条已按“结果不明”保护、不自动重发；排队一条保留）；该任务重启后台后仍保持 paused。

### 新建短信“每日窗口”模式（对数正态发送间隔，双会话协作）

- `sms_tasks.py`：`_validate_schedule`（窗口 HH:MM、start<end、interval_mean 30–7200s、sigma 0.05–1.5、per_hour 1–60）；`startMode=daily_window`；窗口设备行存 `{udid, window_offset, recent_sends}`（忽略 min/max）；`_window_epochs` 本地时区窗口计算；`_lognormal_delay` 任务级对数正态采样；`_device_due` 窗口感知 due + 滑动 60 分钟每设备限速护栏；超窗推送次日窗口开始 + 0–300 秒随机偏移；`_public` 过滤 `recent_sends`/`window_offset` 并新增 `waiting_window` 计数。
- 兼容性：旧均匀 `randint(min,max)` 路径与 `next_delay_seconds` 持久化语义完全不变；无 `schedule` 字段的旧任务行为零变化。
- `web/workspace.html`、`web/dashboard.js`、`web/dashboard.css`：表单新增“每日窗口”单选、窗口起止、平均间隔、σ 档位、每小时护栏；任务列表与详情显示窗口信息。
- 协作：另一 deepcode 会话通过 `.tmp/SESSION_COORDINATION.md` 便签协同完成本部分（逐段 Edit、未覆盖本会话改动、未单独提交）；8 项窗口/限速/采样验证测试已正式并入 `test_sms_tasks.py`（新类 `DailyWindowSmsTaskTests`）。

### 短信列表页识别修复（回应设备 10/18 “未确认短信列表页面”）

- 根因：底部图标最短路径（`classify_footer`：放大镜=列表页、+=会话）一直在用（发送前归位与发后返回均 `toolbar_only=True`），但底部判定只试一次，失败即回退到顶部标题（`Messages, Header`）全量扫描路径，该回退经常性误报“未确认短信列表页面”。
- `native_workspace.py`：`compose_toolbar` 底部扫描失败自动重试 3 次；`list_page(toolbar_only=True)` 不再回退顶部标题全量扫描，彻底失败时报“未确认短信列表底部工具条”并附带实际底部元素快照（自带现场证据）。
- 新增 `test_native_workspace.py` 4 项测试。

### USB 掉线防护收尾（已实机验收）

- `dashboard.py`：`/api/usb-stability/run` 脚本路径修复为 `ROOT/'usb_stability.ps1'`（原路径多一层目录导致点击无反应）。
- `usb_stability.ps1`、`web/workspace.html`：按用户要求精简窗口标题（去掉“手机群控”）、删除“正在做什么/目的/影响”文案与结尾第 3 条反馈提示、缩短 i 弹窗说明。

## 测试与验证

- 统一测试 **89 项全过**：`test_sms_tasks` 43 + `test_dashboard` 13 + `test_workspace_service` 29 + `test_native_workspace` 4；`py_compile`、`node --check` 通过；PowerShell 脚本解析通过（UTF-8 BOM 保留）。
- D 盘安装版：合并文件已热更（sms_tasks.py、dashboard.py、web/dashboard.js、web/dashboard.css、web/workspace.html、native_workspace.py、usb_stability.ps1）；后台经 host_control 协议正常停止/启动（state=running，18 台设备可见）；`bd8a6c5b…` 任务重启后仍为 paused；临时补位文件 `iphone_batch\iphone_batch\usb_stability.ps1` 已清理。

## 遗留项清单（下次会话优先接续）

1. **v0.1.38 正式打包（待用户实机验证后）**：全新 stage + `--host-only`、载荷逐文件清单核对（`usb_stability.ps1` 已跟踪，`test_*.py` 不进载荷）、零设备隔离检查、中英文安装/卸载验证、哈希；本机有现存安装，验证器按规范停止，由用户手动升级验收。
2. **设备 10/18 列表识别实机复测**：新逻辑已避免回退误报；若再失败，错误信息自带底部元素快照，可直接定位 caption 变体并放宽 `classify_footer` 匹配。
3. **“用户操作时自动让路”未实现**（仅方案确认）：判断规则建议为“单机大屏选中该设备 且 最近 N 秒（建议 10s）有用户操作类 foreground 活动”，触发 `SmsTaskWait` 复用现有挂起+5 秒重试自动恢复机制；需要改 dashboard.py 并重启后台，建议与下一轮一起做。
4. **历史实机遗留不变**：设备画面持续 30 秒超时未解决；设备 5 坐标触控偶发失效未根治；上游 pymobiledevice3 锁定 11.50.3；USB 掉线后 HID 静默失效靠手动重连。
5. **未跟踪业务文件**：根目录两个未跟踪 txt（`短信任务_2026-11-25-11-01_剩余55个号码.txt`、`…第43条_核对后决定.txt`）为业务数据，不提交 Git；`.tmp/` 下协调便签与诊断文件不入源码。

## 边界

- 未发送短信、未代发真实输入；短信任务均为用户创建并确认；本会话处置（暂停/取消）均经用户指示或确认。
- 未打包安装包；客户端版本显示保持 v0.1.36（跟随最后打包安装包）。
- 未修改平级 VNC 项目；皮卡丘宿主由皮卡丘项目另行交付；后台启停全程走 host_control 授权协议。
- 远端推送范围按用户当次授权执行；GitHub 仓库项目描述（About）不更改。
