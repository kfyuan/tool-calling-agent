"""命令行入口：单问单答 + 交互式对话。

    python cli.py "各品类销售额占比是多少"
    python cli.py --gate off "你好"
    python cli.py --interactive
"""
import argparse
import json
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _ROOT)

from agent.agent import run  # noqa: E402
from agent.llm import LLM  # noqa: E402


def show(result, show_tools=True):
    if result.gate:
        print("[闸门] need_tools=%s source=%s reason=%s"
              % (result.gate.need_tools, result.gate.source, result.gate.reason))
    if show_tools and result.tool_calls:
        for i, tc in enumerate(result.tool_calls, 1):
            status = "ok" if tc.ok else "ERR"
            arg_preview = json.dumps(tc.args, ensure_ascii=False)
            if len(arg_preview) > 120:
                arg_preview = arg_preview[:120] + "..."
            print("[工具 %d] %s %s %s" % (i, tc.name, status, arg_preview))
    if result.chart_path:
        print("[图表] %s" % result.chart_path)
    print("[轮次] %d   [耗时] %.2fs" % (result.turns, result.latency))
    if result.error:
        print("[错误] %s" % result.error)
    print("")
    print(result.answer or "(无回答)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?", help="要问的问题")
    ap.add_argument("--gate", default="llm", choices=["off", "rule", "llm"])
    ap.add_argument("--backend", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--max-turns", type=int, default=6)
    ap.add_argument("--interactive", "-i", action="store_true")
    args = ap.parse_args()

    llm = LLM(backend=args.backend, model=args.model)

    if args.interactive or not args.question:
        print("后端: %s   闸门: %s   （输入 exit 退出）" % (llm, args.gate))
        history = []
        while True:
            try:
                q = input("\n你 > ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n拜拜")
                break
            if not q:
                continue
            if q.lower() in ("exit", "quit", "q"):
                break
            result = run(q, llm, gate_mode=args.gate, max_turns=args.max_turns)
            print("")
            show(result)
            history.append({"role": "user", "content": q})
            history.append({"role": "assistant", "content": result.answer or ""})
            history = history[-6:]
        return

    result = run(args.question, llm, gate_mode=args.gate, max_turns=args.max_turns)
    show(result)


if __name__ == "__main__":
    main()
