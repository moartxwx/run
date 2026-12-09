"""微信 4.x UI 自动化只读探测(pyweixin)。

用途:在改造 4.x 通道前,确认当前微信版本能否被 UI 自动化读取到
群消息、发送人、图片数量等信息。本脚本不发送任何消息。

前置:
1. 微信 4.x 已登录(小号),保持运行;
2. 已安装依赖:pip install -r requirements-wechat4.txt

用法:
    python scripts/probe_wechat4.py "跑步群"
    python scripts/probe_wechat4.py "跑步群" 30s

运行期间不要动鼠标键盘;脚本会自己打开群窗口并在结束后关闭。
"""

from __future__ import annotations

import json
import sys
import traceback


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    no_members = "--no-members" in sys.argv
    group = args[0] if len(args) > 0 else "跑步群"
    duration = args[1] if len(args) > 1 else "20s"

    try:
        from pyweixin import Contacts, Monitor, Navigator, Tools
    except ImportError as e:
        print(f"[FAIL] 未安装 pywechat127: {e}")
        print("请先执行: .venv\\Scripts\\pip install -r requirements-wechat4.txt")
        return 2

    print("=" * 60)
    print("微信 4.x UI 自动化探测(只读,不发送消息)")
    print(f"目标群: {group}  监听时长: {duration}")
    print("=" * 60)

    try:
        print("[1] 微信信息:", json.dumps(Tools.about_weixin(), ensure_ascii=False))
    except Exception:
        print("[1] 获取微信信息失败:")
        traceback.print_exc()

    if not Tools.is_weixin_running():
        print("[FAIL] Weixin.exe 未运行,请先登录 PC 微信 4.x")
        return 3

    my_name = ""
    try:
        info = Contacts.check_my_info(close_weixin=False)
        my_name = info.get("昵称", "")
        print("[2] 当前账号:", json.dumps(info, ensure_ascii=False))
    except Exception:
        print("[2] 获取当前账号失败:")
        traceback.print_exc()

    members: list[str] = []
    if no_members:
        print("[3] 已跳过群成员读取(--no-members),本次只能验证文本监听")
    else:
        try:
            members = Contacts.get_groupMembers_info(group, close_weixin=False)
            print(f"[3] 群成员({len(members)}):", members[:30])
        except Exception:
            print("[3] 获取群成员失败(继续尝试不带成员监听):")
            traceback.print_exc()

    dialog = None
    try:
        dialog = Navigator.open_seperate_dialog_window(
            friend=group, window_minimize=True, close_weixin=False
        )
        print("[4] 已打开独立聊天窗口:", dialog.window_text() if dialog else None)
    except Exception:
        print("[4] 打开群窗口失败:")
        traceback.print_exc()
        return 4

    try:
        print("[5] 开始监听,请在群里 @小号 发一条『帮助』...")
        result = Monitor.listen_on_chat(
            dialog,
            duration,
            groupMembers=members,
            close_dialog_window=False,
        )
        print("[5] 监听结果:")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception:
        print("[5] 监听失败:")
        traceback.print_exc()
        return 5
    finally:
        try:
            if dialog is not None:
                dialog.close()
        except Exception:
            pass

    print("[OK] 探测结束。请把以上输出(尤其 [1][3][5])完整发给开发者。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
