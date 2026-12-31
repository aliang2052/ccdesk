# CCDesk 剪辑协作手册

Claude、Codex、agy 和 DS Harness 共用同一套命令。先在 CCDesk 根目录运行 `python3 -B studio_cli.py projects`，核对项目编号和路径，再用 `take` 读取剪辑规则、进度与待办。同一条修改由一位 Agent 负责，交接时重新接单核对最新要求。

## 准备 → ① 分镜 → ② 精剪 → 已交付

**只有用户能在 CCDesk 中推进阶段和导出成片。** Agent 可用 `request-phase` 申请，等用户确认再进入下一步。不要直接改阶段字段、调用导出接口或运行成片导出脚本。`done` 只完成一条待办。

- 准备时核对素材、口播、工程帧率和规则，缺信息先问用户。
- ① 分镜阶段按镜号处理意见，改 `分镜.json` 后用 `storyboard` 出新版。**分镜表一律用默认版式（同 `样表_分镜表和播放器/分镜表-样表.html`），不要自己另写 HTML**；命令会截画面、编版本号、切换显示并保留旧版。用户确认后再精剪。
- ② 精剪阶段按标记 ID 修改。动手前用 `start` 备份底稿，修改后运行 `stale` 和相关自查，回看实际画面，再用 `done` 说明结果。如果用户期间又改过要求，重新 `take`。
- 用户点“沉淀”后用 `learn` 出提议。只交提议，不要自己改规则文档。
- 已交付后保留工程、素材与历史。返工时等用户切换阶段。

## 命令速查

下表省略前缀 `python3 -B studio_cli.py`。`ID` 是项目编号，`项` 默认用标记 ID（不用列表序号），加 `--board` 时用镜号。

| 命令 | 用途 |
| --- | --- |
| `projects` | 查看项目、阶段和待办数量 |
| `take ID [--board] [--studio] [--json]` | 接单，默认查看全部，可任选一个渠道 |
| `start ID 项 [说明] [--board]` | 开始处理，自动备份底稿 |
| `progress ID 项 说明` | 更新工作台标记进度 |
| `ask ID 项 问题 [--board]` | 提问并等待用户回复 |
| `done ID 项 修改说明 [--board]` | 回报单条修改结果 |
| `storyboard ID 分镜.json [--cur]` | 按默认版式出一版分镜表并显示 |
| `board-set ID 相对路径.html [--any]` | 换回已有的某一版；`--any` 只在用户明确要别的版式时用 |
| `learn ID [--submit 提议.json]` | 用户点“沉淀”后，读这一期的意见和改动，交回提议；用户勾选的才由 CCDesk 写进规则文档 |
| `request-phase ID 阶段 [说明]` | 申请切换到 `prep`、`board`、`edit` 或 `done` |
| `stale ID` | 检查 edits.json 与底稿是否失配 |
| `capture ID 分镜.json 输出目录 [--cur]` | 截取分镜素材，`--cur` 使用当前修改 |
| `check ID --list` | 离线列出自查脚本 |
| `check ID 脚本名 [参数...]` | 自动启动或复用预览，返回脚本退出码 |

```sh
python3 -B studio_cli.py check sample --list
python3 -B studio_cli.py check sample 截图 复核.jpg 3 0 1.5 2:5:0.5
python3 -B studio_cli.py check sample 查口播卡顿 0 14
```

截图按输出路径、列数、时间点排列，时间段写成起点:终点:间隔（秒，不含终点）。查口播卡顿可指定起点和时长。其余可直接运行查定格、查动效、查花字时长、查删动效、全片播放和对帧。对帧需要 `edit.json` 中的 `pieces`。请阅读输出中的异常时间点，脚本运行成功仍可能发现画面问题。

单独运行 `studio_kit/tools/checks/` 下的脚本时传入 `--url 预览网址 --project 工程目录`，帧率读取自工程的 `project.json`。浏览器自查需要 Python Playwright 和 Chrome，部分脚本还需 Pillow、NumPy。

## 沙盒与目录

本机网络受限时，接单、状态更新、分镜切换和阶段申请等协作请求会自动回退到 `engineDir/.studio_req/`。预览守护进程须在沙盒外运行，工程目录须可写。CLI 自动收发请求和结果。截帧和浏览器自查仍需能访问预览网址。

新项目根目录保存 `视频项目.json`、`素材/`、分镜表和 `工程/`。工程内保存 `project.json`、`data.js`、`scenes.js`、`sources.js`、`assets.js`、音频配置、修改记录及项目资源。公共引擎和界面由 CCDesk 提供，无需复制。

柱子、圆环、卡片、气泡、大数字的表面一期只用一种，记在 `edits.json` 的 `skin` 里（空 = 柔和渐变），用户在“调整 → 配色”里选。

实物花字（`real`）、成套花字（`set`）在 v2 的“换动效”面板里能直接点，存在 `edits.json` 的 `fx` 里。每种能填什么、默认值和画法都在 `core/v2/kit.js`，面板和画面共用这一份。老电视、笔记本屏幕用户不要放进面板。“天空压字”“数字站人后”要先抠出人物，只能写在镜头代码里。

花字发光只有 v2 有。有动效名的花字和成套花字存在那条 `fx` 的 `o.glow`；镜头里直接写的画面文字存在 `edits.json` 的 `glows`，键是 `原文|镜号,镜号`。值是 `{way, k, r, col, move}`，`way` 填 `柔光`、`灯箱` 或 `背光`，没改过的不用写。用户在“调整”里点那句字，或在“换动效”里，都能自己调。

底图的质感在 `edits.json` 的 `bgp` 里：`mat` 填 `哑光`、`金属` 或 `玻璃`（不填就是原来的样子），`matk` 是强弱，0 到 2，1 是标准。用户在“调整 → 选项 → 底图”里也能自己调。

引擎按版本锁定：新建项目用 v2，老项目留在 v1，画面不变，不要手改 `coreVersion`。v2 的花字默认猴尊宋体，能用整镜（`fxMix`、`fxShot`）、连着走（`fxWalk`、`fxScene`）、运镜（`fxMove`）、实物花字（`fxReal`、`fxSet`）、老电视和笔记本屏幕（`fxScr`、`scrCut`），写法看规则文件夹的 `规则/动效清单_自动.md`。镜头代码里写到这些时，素材会自动先读好，不用自己 `await`。

老项目按 `take` 返回的 `engineDir` 原地使用。自带引擎和界面按只读处理，主题同步在预览响应中注入。只改任务涉及的项目底稿和素材，保留用户的 `edits.json` 和历史。
