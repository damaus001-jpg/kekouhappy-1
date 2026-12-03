# 8070 项目存档 · v0.1.52 · 2026-12-03

本次在 v0.1.51 基础上递增至 **v0.1.52**（版本规则：跳过含数字“4”的版本）。**本版已打包安装包**（2026-12-03 构建）：`releases/皮卡丘手机工作台-0.1.52-安装.exe`，204,354,266 字节，SHA256 `c02504b2adf38f67a31052798a2e92811d81cde1ac8052906e069dcac54fd72b`；上一版正式包为 v0.1.51（releases 中 v0.1.51 的 exe/7z/sha256/json 待用户确认删除）。本机 D 盘升级与注册表核验待用户手动运行安装包完成。根目录 `VERSION`、`tools/PACKAGING_8070.md`、README 跟随源码版本 **v0.1.52**，客户端设备列表下方版本显示 v0.1.52。

## 本版源码变更（v0.1.51 之后）

### 阅读区与手机气泡不一致修复（用户于 12-03 实机发现）
- 现象：v0.1.51 客户端设备 03、号码 16513874304，手机气泡我方 2 条/对方 2 条，阅读区我方 3 条/对方 4 条。排查确认 D 盘后端墙文件、账本、reading-progress 与 `/api/messages` 均为 4 条（与手机一致），问题在**前端运行时合并**：实时进度窗口对齐失败时与当前渲染做并集，把重复气泡加进阅读区；随后后端权威记录又和旧渲染合并且“旧数据不删”，7 条永久残留、永不收敛。
- 修复三处：`foreground.js` 收到 `identified/saved` 后端记录后**直接替换**旧渲染，不再 `mergeReadingRows`；`workspace.js` 加载会话同样直接采用后端记录（同源原则）；`mergeReadingRows` 在 progress 模式下对齐失败时**保持已确认历史不变**，等后端保存结果刷新，不再并集追加。本地待核对的发送回执气泡行为不变。
- 逻辑仿真验证闭环：脏数据 7 条 → 后端权威 4 条替换 → progress 窗口无法再污染。

### 状态标记迁移后端持久化（升级/换入口不再丢）
- 用户 12-03 反馈：升级 v0.1.51 后待跟进号码与黄/橙/红状态全没了。排查：这些标记原存浏览器（皮卡丘内嵌 webview）localStorage，8070 升级不碰它，但皮卡丘 webview 存储分区重建会整体丢失；旧数据无法自动找回，需重新标记一次。
- 新增 `device_marks.py`：标记统一存 `.device-data/workspace/device-marks.json`（升级安装包不删除该目录），字段清洗、原子写、1 MiB 上限；旧格式 `remark:'待跟进'` 自动转 followup。
- 后端新增 `GET/POST /api/device-marks`；前端改为后端为准、localStorage 仅作本地缓存：写入时双写并防抖同步，页面加载时拉取后端，发现 localStorage 有后端没有的旧数据自动迁移。
- 新增 `test_device_marks.py` 6 项测试。

### 新建短信文本库保留（用户 12-03 指定）
- 提交创建任务后文本库不再清空，单独记忆 `iphone-new-sms-text-library:v1`；下次打开“新建短信”自动恢复上次文本库（提示“已保留上次短信文本库，可直接复用或修改”），号码/设备/任务名仍为干净默认；用户自己清空文本库后有未提交草稿时不回填。

### 上墙跟手耗时测量埋点（11-29 长期优化主线的基线准备）
- 新增 `wall_timing.py`：JSONL 计时日志 `workspace/timings/wall-timing.jsonl`（10 MB 轮转保留上一轮备份；写入失败不影响上墙主流程）。
- `workspace_service._save_visible_capture` 内部分段计时（merge/commit/write/archive/remember + 总耗时），随返回值附 `timings`。
- `foreground_reader` 在 probe（识别号码）、tick（读取）、verify_sent 记录 native 调用耗时并写入日志，响应附 `timings`；事件分别为 identify/wall/send_save。
- 新增 `test_wall_timing.py` 3 项测试。各段耗时基线待用户实机使用积累数据后分析（分析工具待后续会话）。

## 打包与验收

- 全新 stage `8070-0.1.52-20261203-094357`、`--host-only`；报告 `project=8070`、`version=0.1.52`、`pikachu_host_only=true`、`runtime_data_bundled=false`、`payload_files=17881`（较上版 +2：device_marks.py、wall_timing.py）。
- 载荷清单核对：`device_marks.py`、`wall_timing.py`、`dashboard.py`、`web/foreground.js` 等在载荷；`test_device_marks.py`、`test_wall_timing.py` 未进载荷；无 `.device-data`/短信任务/账本等业务数据。
- 隔离检查通过：零设备工作台、签名访问、未授权启停拒绝、版本 0.1.52、短信入口正常（`offline-install-check.json` ok）。
- 中英文安装/卸载验证未在本机自动执行：验证器按规范检测到现存同 AppId 安装（D 盘 v0.1.51）后拒绝覆盖注册表；由用户手动运行安装包覆盖升级验收。
- 回归：全量 670 项仅 2 个既有裂缝（`test_device_reboot` AST 提取、`test_foreground_reader.tail_reread_yesterday` 断言），HEAD 原版可复现，与本轮无关；工作台访问/网关专项 125 项全过；workspace-access 与 theme Node 测试通过；新增 9 项测试全过。
- 客户端设备列表下方版本显示更新为 v0.1.52（跟随最后打包安装包）。

## 遗留

1. 两个既有测试裂缝（device_reboot AST 提取、foreground_reader yesterday 断言）未修。
2. 任务 21-51 的 14 号剩余号码、任务 08-28 的 02 号 3 个失败号码待用户重发验收。
3. “自动发送在用户操作时自动让路”仍未实现（用户选定仅手动暂停开关）。
4. USB 断连“总有那么两台自己断开”根因仍在观察，未抓到新一轮现场。
5. 皮卡丘宿主（Electron 渲染进程 OOM，Exit Code -536870904）偶发一次，用户选择暂不处理。
6. 升级丢失的黄/橙/红与待跟进标记需用户在皮卡丘内重新标一次；迁移后不再依赖 webview 存储。
7. 上墙跟手各段耗时基线待实机数据积累（埋点已入包），分析工具未写。
8. releases 中 v0.1.51 旧包（exe/7z/sha256/json）待用户确认删除。
9. 本轮远端推送范围待用户决定。
