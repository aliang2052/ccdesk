#!/usr/bin/env python3
"""CCDesk 原生剪辑工作台统一 AI 协作 CLI（供 Claude / Codex / agy / DS Harness 共用）。

常用命令：
  python3 studio_cli.py projects                           列出所有已登记的剪辑项目
  python3 studio_cli.py take <proj_id> [--board|--studio]  接单：标记已收到，并一次性返回目录、进度.md、规则路径与待办明细
  python3 studio_cli.py start <proj_id> <编号> [说明] [--board]
                                                           开工前调用：网页显示处理中，并自动备份 scenes.js/data.js 等底稿
  python3 studio_cli.py progress <proj_id> <编号> <说明>    工作台标记汇报进度
  python3 studio_cli.py ask <proj_id> <编号> <问题> [--board]
                                                           缺少信息时向用户提问
  python3 studio_cli.py done <proj_id> <编号> <改了什么> [--board]
                                                           改好并核对过画面后调用（若用户期间又改过则保留进下一轮）
  python3 studio_cli.py storyboard <proj_id> <分镜.json>   按默认版式出分镜表：截画面、套版式、编版本号、显示到 CCDesk
  python3 studio_cli.py board-set <proj_id> <相对路径.html> 换新版本分镜表（严格限制在项目目录内）
  python3 studio_cli.py learn <proj_id> [--submit 提议.json]
                                                           整理这一期的经验：先读材料，再交提议；用户勾选的才写进规则文档
  python3 studio_cli.py request-phase <proj_id> <board|edit|done> [说明]
                                                           向用户申请进入下一阶段（绝不擅自推进）
  python3 studio_cli.py mix <proj_id>                      按 audio.json 重新合成总音轨 mix.m4a（BGM 引用原文件）
  python3 studio_cli.py stale <proj_id>                    运行失效修改检查（检查 edits.json 与当前底稿是否失配）
  python3 studio_cli.py capture <proj_id> <分镜.json> <输出目录> [--cur]
                                                           从预览服务截帧生成分镜素材
  python3 studio_cli.py check <proj_id> --list             列出自查脚本
  python3 studio_cli.py check <proj_id> <脚本名> [参数...]   运行项目自查

若运行环境沙盒拦截了本机 127.0.0.1 网络，本 CLI 会自动回退为项目工程目录下的 .studio_req/ 文件通道。"""
import argparse
import json
import math
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import studio
from studio_kit.tools import audio_mix, stale_check

CHECKS = ("查定格", "查动效", "查花字时长", "查口播卡顿", "查删动效", "对帧", "截图", "全片播放")


def check_args(description, *, export=False):
    """八个独立入口共用参数校验和工程帧率，按脚本保留原来的检查参数。"""
    name = Path(sys.argv[0]).stem
    parser = argparse.ArgumentParser(description=description, allow_abbrev=False)
    parser.add_argument("--url", required=True, help="CCDesk 项目预览网址")
    parser.add_argument("--project", type=Path, required=True, help="含 project.json 的工程目录")
    if name == "截图":
        parser.add_argument("out", help="输出图片路径")
        parser.add_argument("columns", type=int, help="列数")
        parser.add_argument("times", nargs="+", help="秒数或 起:止:间隔")
    elif name == "查口播卡顿":
        parser.add_argument("start", type=float, nargs="?", default=0, help="起点（秒）")
        parser.add_argument("duration", type=float, nargs="?", default=14, help="时长（秒）")
    args = parser.parse_args()
    try:
        args.config = json.loads((args.project / "project.json").read_text(encoding="utf-8"))
        args.fps = float(args.config["fps"])
        if not math.isfinite(args.fps) or args.fps <= 0:
            raise ValueError("fps 必须为正数")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(f"无法读取工程 project.json 的帧率：{exc}")
    if export:
        url = urlsplit(args.url)
        query = dict(parse_qsl(url.query, keep_blank_values=True))
        query["export"] = "1"
        args.url = url._replace(query=urlencode(query)).geturl()
    return args


def _call(action: str, body: dict) -> dict:
    try:
        return studio.daemon_request("POST", f"/_internal/{action}", body, timeout=15.0)
    except studio.Problem as e:
        # 沙盒拦截本地网络时回退到项目内 .studio_req 文件通道
        pid = body.get("projId")
        if pid and ("连不上" in str(e) or "启动失败" in str(e)):
            rec = studio.resolve_project(pid)
            eng = Path(rec["engineDir"])
            req_dir = eng / ".studio_req"
            req_dir.mkdir(exist_ok=True)
            tid = secrets.token_hex(6)
            rf = req_dir / f"{tid}.req.json"
            res_f = req_dir / f"{tid}.res.json"
            rf.write_text(json.dumps({"action": action, "body": body}, ensure_ascii=False), encoding="utf-8")
            for _ in range(40):
                if res_f.is_file():
                    data = json.loads(res_f.read_text(encoding="utf-8"))
                    res_f.unlink(missing_ok=True)
                    if not data.get("ok"):
                        raise studio.Problem(data.get("error") or "执行失败")
                    return data
                time.sleep(0.25)
            rf.unlink(missing_ok=True)
        raise


def _print_marker(i: int, m: dict, eng: Path) -> None:
    pos = "" if m.get("x") is None else f" 位置({m['x']:.0f},{m['y']:.0f})" + (f" 区域{m['w']:.0f}x{m['h']:.0f}" if m.get("w") else "")
    t = "全片" if m.get("t") is None else f"{m['t']:.2f}s" + (f"-{m['end']:.2f}s" if m.get("end") else "") + f" 第{m.get('shot')}镜"
    src = m.get("source") or "user"
    print(f"  #{i} [{m['id']}] {t}{pos} (状态:{m.get('status') or '待处理'}, 来源:{src})")
    print(f"      要求：{m.get('text') or '（仅图形标注，请看截图）'}")
    if m.get("shot_img"):
        print(f"      截图：{eng / m['shot_img']}")
    for f in m.get("files") or []:
        print(f"      附件：{f.get('name')} -> {eng / f['path']}")


def _print_board(item: dict) -> None:
    ai = item.get("ai") or {}
    parts = [x for x in (item.get("t"), item.get("fx") is not None and ("动效改成 " + (item.get("x") or "见动效数据"))) if x]
    print(f"  镜 {item['no']} (状态:{ai.get('st') or '已提交'})：{'。'.join(parts) or '（空）'}")
    if item.get("fx") is not None:
        print(f"      动效数据：{json.dumps(item['fx'], ensure_ascii=False)}")


def make_board(pid: str, src: Path, cur: bool = False) -> Path:
    """分镜.json → 默认版式的分镜表。原 json 不改，截图和这一版的数据留在 工程/分镜画面/V几。"""
    rec = studio.resolve_project(pid)
    if rec["missing"] or rec.get("isSample"):
        raise studio.Problem("这个项目不能出分镜表")
    try:
        D = json.loads(src.read_text(encoding="utf-8"))
        shots = D["shots"]
        need_shot = any("film" in m for s in shots for m in (s.get("frames") or [s.get("media") or {}]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise studio.Problem(f"分镜.json 读不了：{e}。写法照 {studio.board_example()}")
    ver, out = studio.next_board(rec)
    box = Path(rec["engineDir"]) / "分镜画面" / f"{ver}-{time.strftime('%m%d-%H%M%S')}"
    tools = HERE / "studio_kit" / "tools"
    if need_shot:
        meta = studio.ensure_daemon()
        url = f"http://{pid}.localhost:{meta['port']}/studio/index.html?export=1"
        if subprocess.call([sys.executable, "-B", str(tools / "capture_shots.py"), url, str(src), str(box), "--project", rec["engineDir"], *(["--cur"] if cur else [])]):
            raise studio.Problem("截画面没成功，原因见上面")
        D = json.loads((box / "storyboard.json").read_text(encoding="utf-8"))
    else:
        box.mkdir(parents=True)
        for s in D["shots"]:
            for m in s.get("frames") or [s.get("media") or {}]:
                for k in ("src", "draw"):
                    if m.get(k):
                        m[k] = str((src.resolve().parent / Path(m[k]).expanduser()).resolve())
    D["title"], D["version"] = D.get("title") or rec["title"], ver
    (box / "storyboard.json").write_text(json.dumps(D, ensure_ascii=False, indent=1), encoding="utf-8")
    env = {**os.environ, "JIANJI_WEB": str(studio.rules_dir() / "02_代码工程模板" / "web")}
    if subprocess.call([sys.executable, "-B", str(tools / "make_storyboard.py"), str(box / "storyboard.json"), str(out)], env=env):
        raise studio.Problem("没有出表，照上面的提示改 分镜.json 再运行一次")
    _call("board-set", {"projId": pid, "board": out.relative_to(Path(rec["root"])).as_posix()})
    print(f"分镜表 {ver} 已显示在 CCDesk：{out}")
    return out


def learn_cmd(pid: str, src: Path | None) -> None:
    if src:
        try:
            D = json.loads(src.read_text(encoding="utf-8"))
            body = dict(items=D["items"], note=D.get("note") or "")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise studio.Problem(f"提议读不了：{e}")
        print(f"已交回 {_call('learn', {'projId': pid, **body})['n']} 条提议，显示在工作台右侧“沉淀”里，等用户勾选。不要自己改规则文档。")
        return
    r = _call("learn", {"projId": pid})
    p, eng = r["project"], Path(r["project"]["engineDir"])
    print(f"=== 整理这一期的经验：{p['title']} ({p['id']}) ===\n工程目录：{eng}\n规则文档：{r['rulesDoc']}")
    print(f"\n--- 工作台里提过的意见（{len(r['marks'])} 条）---")
    for m in r["marks"]:
        print(f"  #{m['n']} " + (f"第{m['shot']}镜" if m["shot"] else "全片") + ("" if m["done"] else "（还没改完）") + f"：{m['text']}" + (f"\n      改法：{m['reply']}" if m["reply"] else ""))
    if r["again"]:
        print("\n--- 同一镜提过好几次（重点看）---")
        for a in r["again"]:
            print(f"  第{a['shot']}镜：" + "、".join(f"#{n}" for n in a["ns"]))
    if r["board"]:
        print("\n--- 当前分镜表上提过的意见 ---")
        for b in r["board"]:
            print(f"  镜{b['no']}：{b['text']}" + (f" 动效改成 {b['fx']}" if b["fx"] else "") + (f"\n      改法：{b['reply']}" if b["reply"] else ""))
    if r["adjusted"]:
        print("\n--- 工作台里直接调过的地方（多数是用户自己动手改的）---")
        print("\n".join("  " + s for s in r["adjusted"]))
    if r["progressMd"]:
        print("\n--- 进度.md ---\n" + r["progressMd"].strip())
    if r["saved"]:
        print("\n--- 这一期已经沉淀过的，不要再提 ---\n" + "\n".join("  " + s for s in r["saved"]))
    print("\n--- 规则文档的章节（section 只能从这里选）---\n" + "\n".join(f"  {s['no']} {s['name']}" for s in r["sections"]))
    print(f"""
--- 要做的事 ---
从上面的材料里找出下一期还用得上的，一般 3–10 条，宁缺毋滥：
- 反复调整：同一处或同一类问题改了好几次，下次怎么一次做对
- 教训：出过的错、返工的原因、怎么避免
- 动效方案：用户认可的动效、转场设计，写清怎么做、什么时候用
- 效果优化：能让画面、节奏、声音更好的做法，可以是你的新建议，why 里写明“新建议，未试”
要求：
1. 先读规则文档里相关的几节（用章节号搜，不用整份读），已经写过的不要再提。
2. 写成以后都能用的规则，不写“第几镜改成什么”；只在这一条片子里成立的不提。
3. 产品名、机构名、人名、价格换成代称。
4. 和现有规则冲突、或者是把它说得更准，就在 replaces 里照抄旧规则那一整行，用户同意才替换。
5. 不编造：材料里没有的不说成用户的意见。拿不准动效怎么做的，去看工程里的 scenes.js。
6. 用大白话，用户不懂代码。
写成 {eng / '沉淀提议.json'}：
{{"note": "一句话说明，可空；没有值得沉淀的就 items 留空并在这里说明", "items": [
  {{"kind": "教训", "title": "十来个字的标题", "rule": "具体怎么做，一两句话", "why": "为什么提这条，这期发生了什么", "from": [3, 7], "section": "5.3", "replaces": ""}}
]}}
kind 只能是：反复调整、教训、动效方案、效果优化。from 是上面意见的 # 编号，没有就写 []。
写好后运行：
python3 "{HERE / 'studio_cli.py'}" learn {pid} --submit "{eng / '沉淀提议.json'}"
报错就按提示改了再交。只出提议，不要改片子，也不要自己改规则文档。""")


def main(argv=None):
    ap = argparse.ArgumentParser(description="CCDesk 剪辑工作台统一 AI 协作 CLI")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("projects", help="列出所有剪辑项目")

    p_take = sub.add_parser("take", help="接单并输出完整上下文")
    p_take.add_argument("proj_id")
    p_take.add_argument("--board", action="store_true")
    p_take.add_argument("--studio", action="store_true")
    p_take.add_argument("--json", action="store_true")

    p_mix = sub.add_parser("mix", help="按 audio.json 重新合成总音轨 mix.m4a")
    p_mix.add_argument("proj_id")

    p_start = sub.add_parser("start", help="开始处理某条分镜或标记（自动备份底稿）")
    p_start.add_argument("proj_id")
    p_start.add_argument("item_id")
    p_start.add_argument("msg", nargs="?", default="")
    p_start.add_argument("--board", action="store_true")

    p_prog = sub.add_parser("progress", help="更新工作台标记处理进度")
    p_prog.add_argument("proj_id")
    p_prog.add_argument("item_id")
    p_prog.add_argument("msg")

    p_ask = sub.add_parser("ask", help="就某条分镜或标记向用户提问")
    p_ask.add_argument("proj_id")
    p_ask.add_argument("item_id")
    p_ask.add_argument("msg")
    p_ask.add_argument("--board", action="store_true")

    p_done = sub.add_parser("done", help="标记某条分镜或标记已完成")
    p_done.add_argument("proj_id")
    p_done.add_argument("item_id")
    p_done.add_argument("msg")
    p_done.add_argument("--board", action="store_true")

    p_bset = sub.add_parser("board-set", help="切换项目当前分镜表 HTML（仅限项目目录内）")
    p_bset.add_argument("proj_id")
    p_bset.add_argument("rel_html")
    p_bset.add_argument("--any", action="store_true", help="用户当期明确要别的版式时才用")

    p_sb = sub.add_parser("storyboard", help="按默认版式出一版分镜表，并在 CCDesk 里显示")
    p_sb.add_argument("proj_id")
    p_sb.add_argument("src", type=Path, help="分镜.json")
    p_sb.add_argument("--cur", action="store_true", help="截画面时带上用户在工作台里的修改")

    p_learn = sub.add_parser("learn", help="整理这一期的经验，交提议给用户挑")
    p_learn.add_argument("proj_id")
    p_learn.add_argument("--submit", type=Path, help="写好的提议 json")

    p_req = sub.add_parser("request-phase", help="向用户申请推进到下一阶段")
    p_req.add_argument("proj_id")
    p_req.add_argument("phase", choices=["prep", "board", "edit", "done"])
    p_req.add_argument("note", nargs="?", default="")

    p_stale = sub.add_parser("stale", help="检查 edits.json 与底稿之间的失效修改")
    p_stale.add_argument("proj_id")

    p_cap = sub.add_parser("capture", help="从预览服务截帧生成分镜表素材")
    p_cap.add_argument("proj_id")
    p_cap.add_argument("src", type=Path)
    p_cap.add_argument("out", type=Path)
    p_cap.add_argument("--cur", action="store_true")

    p_check = sub.add_parser("check", help="列出或运行工程自查脚本", allow_abbrev=False)
    p_check.add_argument("proj_id")
    p_check.add_argument("--list", action="store_true", help="列出可用自查脚本")
    p_check.add_argument("args", nargs=argparse.REMAINDER, help="--list 或 脚本名 [参数...]")

    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return

    try:
        if a.cmd == "projects":
            data = studio.list_all(ensure_preview=False)
            for p in data["projects"]:
                print(f"{p['id']}  [{p['phaseLabel']}]  {p['title']}  (分镜待办:{p['boardPending']} 标记待办:{p['markersOpen']})  {p['root']}")
            if not data["projects"]:
                print("暂无剪辑项目")
            return

        if a.cmd == "take":
            ch = "board" if (a.board and not a.studio) else "studio" if (a.studio and not a.board) else "all"
            r = _call("take", {"projId": a.proj_id, "channel": ch})
            if a.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
                return
            p = r["project"]
            eng = Path(p["engineDir"])
            print(f"=== 项目：{p['title']} ({p['id']}) · 阶段：{p['phase']} ===")
            print(f"项目目录：{p['root']}")
            print(f"工程目录：{p['engineDir']}")
            print(f"剪辑规则：{r['rulesDoc']}")
            if r.get("progressMd"):
                print("\n--- 进度.md ---")
                print(r["progressMd"].strip())
            found = r.get("materials") or {}
            if any(found.get(k) for k in ("voice", "video", "image", "audio")):
                print("\n--- 素材（原文件，不要移动或改动）---")
                for k, name in (("voice", "口播"), ("video", "录屏/视频"), ("image", "图片"), ("audio", "其他音频")):
                    if found.get(k):
                        print(f"{name} {len(found[k])} 个：" + "、".join(found[k][:12]) + (" …" if len(found[k]) > 12 else ""))
            if r.get("bgm"):
                print("\n--- BGM（按这个顺序用，每首在哪里切换按内容定；引用原文件，不要复制）---")
                for i, b in enumerate(r["bgm"], 1):
                    print(f"  {i}. {b['name']}  audio.json 里 src 写 \"{b['src']}\"" + ("  （原文件暂时找不到）" if b["missing"] else f"\n     原文件：{b['path']}"))
                print(f"  改完 audio.json 后运行 python3 \"{HERE / 'studio_cli.py'}\" mix {p['id']} 重新合成总音轨")
            if p["phase"] in ("prep", "board") or r["openBoard"]:
                print("\n--- 出分镜表（一律用默认版式，不要自己另写 HTML）---")
                print(f"  先写或改 分镜.json（写法照 {studio.board_example()}），再运行：")
                print(f"  python3 \"{HERE / 'studio_cli.py'}\" storyboard {p['id']} \"{eng / '分镜.json'}\"")
                b = (p.get("board") or {}).get("current") or ""
                if b and not studio.is_std_board(Path(p["root"]) / b):
                    print(f"  注意：现在这张 {b} 不是默认版式，下次出表时换过来。")
            if r["takenBoard"] or r["openBoard"]:
                print(f"\n--- 分镜修改（本次新接 {len(r['takenBoard'])} 条，未完共 {len(r['openBoard'])} 条）---")
                for it in r["openBoard"]:
                    _print_board(it)
            if r["takenStudio"] or r["openStudio"]:
                print(f"\n--- 工作台标记（本次新接 {len(r['takenStudio'])} 条，未完共 {len(r['openStudio'])} 条）---")
                for idx, m in enumerate(r["openStudio"], 1):
                    _print_marker(idx, m, eng)
            if r.get("heldStudio"):
                print(f"\n另有 {r['heldStudio']} 条标记用户还没发出来，先不要处理。")
            if r.get("learn"):
                print(f"\n用户还想整理这一期的经验，修改做完后运行：\npython3 \"{HERE / 'studio_cli.py'}\" learn {p['id']}")
            if not (r["openBoard"] or r["openStudio"]):
                print("\n当前没有待处理的分镜修改或工作台标记。")
            return

        if a.cmd == "start":
            if a.board:
                _call("board-ai", {"projId": a.proj_id, "no": a.item_id, "status": "doing", "msg": a.msg})
            else:
                _call("marker-ai", {"projId": a.proj_id, "act": "start", "id": a.item_id, "msg": a.msg})
            print("已标记开始处理（并已自动备份底稿）。")
            return

        if a.cmd == "progress":
            _call("marker-ai", {"projId": a.proj_id, "act": "progress", "id": a.item_id, "msg": a.msg})
            print("进度已更新。")
            return

        if a.cmd == "ask":
            if a.board:
                _call("board-ai", {"projId": a.proj_id, "no": a.item_id, "status": "ask", "msg": a.msg})
            else:
                _call("marker-ai", {"projId": a.proj_id, "act": "ask", "id": a.item_id, "msg": a.msg})
            print("问题已显示在网页上，等待用户回复。")
            return

        if a.cmd == "done":
            if a.board:
                r = _call("board-ai", {"projId": a.proj_id, "no": a.item_id, "status": "done", "msg": a.msg})
            else:
                r = _call("marker-ai", {"projId": a.proj_id, "act": "done", "id": a.item_id, "msg": a.msg})
            if r.get("again"):
                print("注意：用户提交后又改过这一项，已保留进下一轮，请重新接单查看最新要求。")
            else:
                print("已标记完成。")
            return

        if a.cmd == "board-set":
            r = _call("board-set", {"projId": a.proj_id, "board": a.rel_html, "any": a.any})
            print("已切换当前分镜表：", r["project"]["board"]["current"])
            return

        if a.cmd == "storyboard":
            make_board(a.proj_id, a.src, a.cur)
            return

        if a.cmd == "learn":
            learn_cmd(a.proj_id, a.submit)
            return

        if a.cmd == "request-phase":
            _call("request-phase", {"projId": a.proj_id, "phase": a.phase, "note": a.note})
            print(f"已向用户发起阶段推进申请（目标阶段：{a.phase}），请等待用户在 CCDesk 界面确认。")
            return

        if a.cmd == "mix":
            eng = Path(studio.resolve_project(a.proj_id)["engineDir"])
            print("已重新合成总音轨：", audio_mix.rebuild(eng))
            return

        if a.cmd == "stale":
            rec = studio.resolve_project(a.proj_id)
            rep = stale_check.check_stale(Path(rec["engineDir"]))
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return

        if a.cmd == "check":
            if a.list or a.args == ["--list"]:
                print(*CHECKS, sep="\n")
                return
            name = (a.args.pop(0) if a.args else "").removesuffix(".py")
            if name not in CHECKS:
                p_check.error("请指定有效的自查脚本，用 --list 查看可用名称")
            if any(arg.split("=", 1)[0] in ("--url", "--project") for arg in a.args):
                p_check.error("预览网址和工程目录由项目编号自动确定")
            rec = studio.resolve_project(a.proj_id)
            meta = studio.ensure_daemon()
            url = f"http://{a.proj_id}.localhost:{meta['port']}/studio/index.html"
            script = HERE / "studio_kit" / "tools" / "checks" / f"{name}.py"
            sys.exit(subprocess.call([sys.executable, "-B", str(script), "--url", url,
                                      "--project", rec["engineDir"], *a.args]))

        if a.cmd == "capture":
            meta = studio.ensure_daemon()
            rec = studio.resolve_project(a.proj_id)
            url = f"http://{a.proj_id}.localhost:{meta['port']}/studio/index.html?export=1"
            cmd = [sys.executable, "-B", str(HERE / "studio_kit" / "tools" / "capture_shots.py"), url, str(a.src), str(a.out), "--project", rec["engineDir"]]
            if a.cur:
                cmd.append("--cur")
            sys.exit(subprocess.call(cmd))
    except studio.Problem as e:
        sys.exit(f"失败：{e}")


if __name__ == "__main__":
    main()
