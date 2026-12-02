# 8070 项目存档 · v0.1.50 · 2026-12-01

本次在 v0.1.39 基础上递增至 **v0.1.50**（版本规则：跳过含数字“4”的版本，40–49 全部跳过）。**本版已打包安装包**（2026-12-01 构建）：`releases/皮卡丘手机工作台-0.1.50-安装.exe`，204,351,910 字节，SHA256 `340fe2a2bc1a522fa42e5a76f9f971482b53b4b44d01df70a2559a30c1dbb2c8`；上一版正式包为 v0.1.39（旧包 4 个文件已按用户确认删除，releases 仅保留本版交付包及配套 `.sha256`/`.json`）。本机 D 盘已热更新 v0.1.50 合并源码并重启后台验证。客户端设备列表下方版本显示已同步为 **v0.1.50**（跟随最后打包安装包）；根目录 `VERSION`、`tools/PACKAGING_8070.md` 跟随源码版本 **v0.1.50**。

## 本版源码变更

### 界面命名统一
- 用户于 2026-12-01 指定：实时画面板块左侧竖排手机编号按钮栏统一称为**实时画面列表栏**（DOM `#current-display-devices`），已记入 `AGENTS.md`；JS 内部命名 `switcher` 系列统一为 `screenListBar` 系列；HTML/CSS/JS 均加中文注释。

### 设备状态标记：待解IM（橙）/ 待换卡（红）
- 设备右键菜单（实时画面列表栏编号按钮与设备列表小卡片共用）新增「状态标记」分组：**待解IM（橙色）**、**待换卡（红色）**，可同时勾选，同时勾选时**红色优先**（用户确认）。
- 实时画面列表栏编号按钮与设备列表小卡片（`.monitor-tile`）同步变色，小卡片标题栏显示「待解IM/待换卡」文字标签；悬停与选中状态不掩盖标记色。
- 标记保存在浏览器 localStorage 设备编号记录（`pending_im`/`pending_card` 字段），刷新保持；实时画面列表栏右键（含 Shift+F10/菜单键）弹出同一菜单。

### 自动发送让路：暂停/继续当前设备自动发送（黄）
- 用户反馈：正在操作某台设备时，自动发送仍强占该设备（原有设计是任务优先、操作被禁用）。经确认采用**手动开关**方案。
- 右键菜单新增「自动发送」分组：活动任务中的设备显示**「暂停当前设备自动发送」/「继续当前设备自动发送」**；暂停期间设备按钮与列表小卡片显示**黄色**（黄色优先于橙/红，用户确认），继续后恢复原色。
- 后端：`sms_tasks.py` 新增 `active_device_status`/`active_identifier`；`dashboard.py` `/api/state` 为每台设备下发 `sms_task_active`/`sms_paused`，新增 `POST /api/sms-tasks/active/device-pause|device-resume`（活动任务自动定位，恢复需设备可控制）。
- 暂停为队列级：正在发送中的一条完成后停止，后续号码排队等待；任务列表弹窗中设备暂停状态不变。

### 短信任务底部工具条修复（设备 10/17 无法自动发送）
- 根因：10、17 号 AX 审计焦点停在 MobileSMS 之外，底部反向扫描只返回**单个空 caption 元素**（`event_timeout`）；既有锁定恢复条件只认“无元素/状态栏元素”，未把空 caption 纳入，恢复逻辑被跳过。
- `native_workspace.py`：`compose_toolbar` 把空 caption 观察也视为焦点跑偏，触发 `lock_sms_audit_target` 后重试。
- 实机验证：两台设备锁定 MobileSMS 后立即读到 `Compose, Button`；修复后 compose_toolbar 对 10/17 均返回 OK。
- 今日任务「短信任务 2026-12-01-14-05」结果：301 条中 211 成功、90 失败（08 号 30 条为 USB 配对/信任问题——已由用户重连处理；10/17 各 30 条为本修复对象），失败号码由用户「重发失败号码」验收。

### USB 断连监看
- 新增 `tools/usb_watch.ps1`：每 2 秒快照 iPhone/集线器 PnP 设备（ADD/REMOVE 记录时间戳），每 10 秒抓 Kernel-PnP 系统事件（219/225 等），日志写入 `iphone_batch/.device-data/usb-watch/`。
- 历史线索：11-24 14:13 AppleMobileDeviceService.exe 在 30 秒内主动弹出 7 台 iPhone 接口（事件 225，含 01 号当前接口）；11-18 00:51 多台 iPhone WudfRd 驱动加载失败（事件 219）；“USB 自己断开”部分为苹果服务主动弹设备，与硬件无关。
- 设备 1、14 曾连不上：14 号为信任配对失效（「无法建立手机可信连接」），按右键「重新连接此设备」处理；01 号隧道自愈恢复。13 号经总 USB 重插恢复。

## 打包与验收

- 全新 stage `8070-0.1.50-20261201-204136`、`--host-only`；报告 `project=8070`、`pikachu_host_only=true`、`runtime_data_bundled=false`、`control_protocol=1`、payload_files 17879，清单核对无业务数据/凭据。
- 隔离检查通过：零设备工作台、签名 200/未签名 403、未授权启停拒绝、直接 dashboard 拒绝、页面版本 v0.1.50、新建短信入口正常。
- 回归：本次变更相关 86 项全过；全量 664 项中 2 个失败为既有裂缝（`test_device_reboot` AST 提取、`test_foreground_reader` 断言），HEAD 版本即可复现，与本版改动无关。
- 中英文安装/卸载验证未在本机执行：验证器检测到现存 8070 安装（`D:\PikachuPhoneWorkbench`）后按规范停止，由用户手动升级验收。
- D 盘热更文件：`web/workspace.html`、`web/dashboard.js`、`web/dashboard.css`、`native_workspace.py`、`sms_tasks.py`、`dashboard.py`；热更后已通过 host_control 协议重启后台并确认 dashboard_ready。热更前 D 盘原文件备份在临时目录 `%TEMP%\8070-d-backup-20261201` 与 `8070-d-backup-20261202`。

## 遗留

1. 待解IM/待换卡/暂停黄色的完整验收需用户实机确认（打包前已在热更环境可用）。
2. 「重发失败号码」对 08/10/17 三台的实机结果待用户确认。
3. 自动发送“用户操作自动让路”本次未做（用户选定仅手动开关），如需要后续再加。
4. USB 断连根因观察继续：`tools/usb_watch.ps1` 持续监看中，待抓到“自己断开”现场再定修复。
5. 两个全量测试裂缝（device_reboot AST 提取、foreground_reader 断言）留待下一轮。
6. 本版安装包未在本机做中英文安装/卸载验证（有现存安装），需用户手动升级验收或在新电脑安装验收。
7. `tools/usb_watch.ps1` 为新增监看工具，已入库；工作区两个短信任务 txt（11-25）为用户数据，未入库。
8. 本轮已推送远端（普通推送，非强推）：master v0.1.50（本地存档提交 `d7eb8ec`）与标签 v0.1.50；后续同版本跟进提交继续推送。
