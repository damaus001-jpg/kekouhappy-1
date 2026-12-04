# 8070 项目存档 · v0.1.55 · 2026-12-04

本次在 v0.1.53 基础上递增至 **v0.1.55**（版本规则：跳过含数字“4”的版本，v0.1.54 跳过）。**本版已打包安装包**（2026-12-04 构建）：`releases/皮卡丘手机工作台-0.1.55-安装.exe`，204,322,436 字节，SHA256 `de2aa8a53a69e8235f4708abd2273445420e1c38b6d70d6daca7fdd5867cd12f`；上一版正式包为 v0.1.53（v0.1.51/v0.1.52/v0.1.53 旧包文件待用户确认删除）。本机 D 盘升级与注册表核验待用户手动运行安装包完成。根目录 `VERSION`、`tools/PACKAGING_8070.md`、README 跟随源码版本 **v0.1.55**，客户端设备列表下方版本显示 v0.1.55。

## 本版源码变更（v0.1.53 之后，上墙跟手双 AI 协作成果）

协作方式：两个会话通过 `chat.md` 互派任务与复核，全部改动逐段增量落码、双方复核后 `[PROJECT_DONE]`（仅代表源码+模拟联调完成，`chat.md` 属协作脚手架不提交仓库）。

### 评审两处修复（`.tmp/wall-review-deepseek.txt` 对照）
- **长重叠衔接**：`message_ledger.append_verified_window` 重叠上限从 8 放开到 `min(len(old),len(new))`，9/10/12 条唯一重叠不再误判不衔接；锚点唯一性、完整顺序核对、重复前插保护、时间戳归一化全部保留；新增长重叠、两条真实同文各保留一次、三条同文歧义拒绝 3 个合成测试。
- **同 ID 内容更新**：`foreground.js` 用 `wallReadingSignature`（side/text/time/kind/date/date_label/送达/发送方式/已读时间）判断无变化才跳过重绘；同 ID 会话 1→2 条、日期、发送方式、已读时间任一变化都渲染。

### 一次进入端到端计时
- `viewer.js` 的 `tap-complete` 携带手指抬起时间 `tapReleasedAt`（`performance.timeOrigin+event.timeStamp`）；顶层 `phone-activity` 透传。
- `foreground.js`：`beginAttempt` 生成 `attempt_id`（合法字符，T0 用 tapReleasedAt）、`probe/tick` 透传同一 ID、`presentAfterPaint` 双 rAF 后校验（attempt/generation/设备/号码/签名不变）再上报 `wall_presentation`；`presented` 仅在来源 progress/saved 且消息非空、号码一致、内容较进入前变化时上报；失败 outcome 含 not_found/busy/error/paused/cancelled/timeout/trust_required，切设备/切会话报 cancelled，一次进入只报一次。
- 后端：`dashboard.py` `/api/foreground` 新增 `wall_presentation` 动作（沿用设备控制权限）；`wall_timing.py` 增 `wall_attempt_id` 校验与 `record_presentation`（匿名 `browser_wall` 事件：attempt_id/outcome/elapsed_ms/source，300 秒上限）；`foreground_reader` 的 `identify`/`wall` 事件携带 attempt_id 与 phase（identified/not_found/waiting/saved/first_tail/fallback）。

### 老会话首轮短尾读
- `native_foreground.py` 新增 `auto_first_tail`：`confirmed_title` 重核准号码 → `read_window(tail=True)` 读底部短窗 → 二次复核号码 → `confirm_tail_bottom(verify_anchor=True)` 走到底部；锚点校验要求 `element_id` 相同且 `(side,text,time,kind)` 一致，同文不同物理气泡拒绝扩展；临时会话（子进程）与常驻 `ForegroundAXSession` 均已接通；`native_workspace` 动作白名单同步。
- `foreground_reader`：`first_tail_done` 标记“首轮”只指 probe 后第一次读取；老会话首轮仅对已确认账本（overlap_confirmed=True、无 pending）启用；号码一致 + bottom_confirmed + context_fingerprint + 无 unclassified + bounded_complete + 与历史唯一衔接才保存首批；有新增气泡 5 秒后完整读取后台补齐，无新增转普通 tail 轮询；歧义/短窗不够/标题未确认一律不改墙上数据、立即转 auto_read。

### 归档与前台查询同源
- `message_archive.conversations` 不再用 traversal 未确认观察替换已保存气泡；`foreground_reader._records` 不再在 pending 时挑选更长的未确认窗口；已确认历史始终权威，未确认窗口只用于实时进度。

## 打包与验收

- 全新 stage `8070-0.1.55-20261204-094116`、`--host-only`；报告 `project=8070`、`version=0.1.55`、`pikachu_host_only=true`、`runtime_data_bundled=false`、`payload_files=17881`。
- 载荷清单核对：上墙相关源码与 web 文件均在载荷；`test_wall_presentation.cjs` 等测试文件未进载荷；无 `.device-data`/短信任务/账本/计时日志等业务数据。
- 隔离检查通过：零设备工作台、签名访问、未授权启停拒绝、版本 0.1.55、短信入口正常（`offline-install-check.json` ok）。
- 中英文安装/卸载验证未在本机自动执行：验证器按规范检测到现存同 AppId 安装（D 盘 v0.1.51）后拒绝覆盖注册表；由用户手动运行安装包覆盖升级验收（可从 0.1.51 直接升到 0.1.55）。
- 回归：全量 696 项仅 1 个既有错误（`test_device_reboot` AST 提取，HEAD 原版可复现）；工作台访问/网关专项 125 项全过；workspace-access 与 theme Node 测试通过；`wall_presentation`、`foreground_progress` 专项通过；JS/Python 语法全过。
- 客户端设备列表下方版本显示更新为 v0.1.55（跟随最后打包安装包）。

## 遗留

1. **真机验收待做**（本版核心）：新会话、老会话有新消息、连续同文、快速 A→B 四类场景；重点观察 `wall-timing.jsonl` 中 `first_tail=True` 的短尾命中率（element_id 不稳定会安全回退，正确性无损但影响提速收益）与 `browser_wall` 的点击→呈现 elapsed_ms 分布。若命中率过低或回退场景更慢，可调 `verify_anchor` 校验强度或底部核验超时（4 秒）。
2. 既有测试裂缝 1 个：`test_device_reboot` AST 提取错误（`tail_reread_yesterday` 已在协作过程中转绿）。
3. 任务 21-51 的 14 号剩余号码、任务 08-28 的 02 号 3 个失败号码待用户重发验收。
4. USB 断连“总有那么两台自己断开”根因仍在观察。
5. 皮卡丘宿主（Electron 渲染进程 OOM）偶发问题用户选择暂不处理。
6. releases 中 v0.1.51、v0.1.52、v0.1.53 旧包文件待用户确认删除。
7. 本轮远端推送范围待用户决定。
8. `chat.md` 为本次双 AI 协作脚手架，未提交仓库（如需留档可另行处理）。
