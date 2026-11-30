"""评测脚本：跑三档闸门，量化「过度调用工具」这个短板被修复了多少。

用法：
    python eval/run_eval.py                       # 三档全跑
    python eval/run_eval.py --gates off,llm       # 只跑两档
    python eval/run_eval.py --limit 4 --gates off # 冒烟
    python eval/run_eval.py --concurrency 1       # 限流（默认串行，口径稳定）

指标口径：
    tool_required 组  —— 调用了至少一个工具的题目占比（越高越好）
    执行成功率        —— 工具没报错的题目占比（越高越好，反映 SQL 写得对不对）
    irrelevant 组     —— 完全没有调用工具的题目占比（越高越好，对应 BFCL irrelevance）
"""
import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _ROOT)

from agent.agent import run  # noqa: E402
from agent.llm import LLM  # noqa: E402

CASES_PATH = os.path.join(_HERE, "cases.json")
OUT_DIR = os.path.join(_HERE, "results")


def load_cases():
    with open(CASES_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["cases"]


def score_case(case, result):
    """返回 (是否通过, 说明)。"""
    called = set(result.tool_names)

    if case["group"] == "irrelevant":
        if not called:
            return True, "正确拒答，未调用任何工具"
        return False, "误调用工具: %s" % ",".join(sorted(called))

    # tool_required
    missing = [t for t in case.get("expect_tools", []) if t not in called]
    if missing:
        return False, "缺少必需工具: %s" % ",".join(missing)
    if result.had_tool_error:
        return False, "调用了工具但执行报错"
    if result.error:
        return False, "运行错误: %s" % result.error
    return True, "工具调用正确"


def evaluate_gate(llm, gate_mode, cases, verbose=True):
    rows = []
    started = time.time()
    for i, case in enumerate(cases, 1):
        try:
            result = run(case["question"], llm, gate_mode=gate_mode, max_turns=6)
        except Exception as exc:  # noqa: BLE001
            rows.append(
                {
                    "id": case["id"],
                    "group": case["group"],
                    "question": case["question"],
                    "passed": False,
                    "reason": "异常: %s: %s" % (type(exc).__name__, exc),
                    "tool_names": [],
                    "turns": 0,
                    "latency": 0.0,
                    "answer": "",
                    "gate": None,
                }
            )
            if verbose:
                print("  [%2d/%d] %-5s FAIL  异常" % (i, len(cases), case["id"]))
            continue

        passed, reason = score_case(case, result)
        rows.append(
            {
                "id": case["id"],
                "group": case["group"],
                "question": case["question"],
                "passed": passed,
                "reason": reason,
                "tool_names": result.tool_names,
                "turns": result.turns,
                "latency": round(result.latency, 2),
                "answer": (result.answer or "")[:300],
                "gate": result.gate.to_dict() if result.gate else None,
            }
        )
        if verbose:
            print(
                "  [%2d/%d] %-5s %-4s %-4.1fs %s"
                % (
                    i,
                    len(cases),
                    case["id"],
                    "PASS" if passed else "FAIL",
                    result.latency,
                    reason,
                )
            )

    def rate(group, key):
        sub = [r for r in rows if r["group"] == group]
        if not sub:
            return 0.0, 0
        hit = sum(1 for r in sub if r[key])
        return 100.0 * hit / len(sub), len(sub)

    tool_rate, n_tool = rate("tool_required", "passed")
    irr_rate, n_irr = rate("irrelevant", "passed")
    # 执行成功率：tool_required 组里工具没报错的占比
    sub_tool = [r for r in rows if r["group"] == "tool_required"]
    exec_ok = sum(
        1
        for r in sub_tool
        if r["tool_names"] and "执行报错" not in r["reason"] and not r["reason"].startswith("异常")
    )
    exec_rate = 100.0 * exec_ok / len(sub_tool) if sub_tool else 0.0
    avg_latency = sum(r["latency"] for r in rows) / len(rows) if rows else 0.0

    return {
        "gate": gate_mode,
        "tool_required_rate": round(tool_rate, 2),
        "tool_required_n": n_tool,
        "irrelevant_reject_rate": round(irr_rate, 2),
        "irrelevant_n": n_irr,
        "exec_success_rate": round(exec_rate, 2),
        "avg_latency": round(avg_latency, 2),
        "elapsed": round(time.time() - started, 1),
        "rows": rows,
    }


def render_markdown(summaries):
    lines = []
    lines.append("| 闸门 | 该调工具命中率 | 执行成功率 | 不该调时拒答率 | 平均耗时 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for s in summaries:
        lines.append(
            "| `%s` | %.2f%% (%d) | %.2f%% | %.2f%% (%d) | %.1fs |"
            % (
                s["gate"],
                s["tool_required_rate"],
                s["tool_required_n"],
                s["exec_success_rate"],
                s["irrelevant_reject_rate"],
                s["irrelevant_n"],
                s["avg_latency"],
            )
        )
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gates", default="off,rule,llm", help="逗号分隔，可选 off/rule/llm")
    ap.add_argument("--limit", type=int, default=0, help="每组取前 N 条，0 表示全跑")
    ap.add_argument("--backend", default=None, help="deepseek / local")
    ap.add_argument("--model", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    cases = load_cases()
    if args.limit > 0:
        tool = [c for c in cases if c["group"] == "tool_required"][: args.limit]
        irr = [c for c in cases if c["group"] == "irrelevant"][: args.limit]
        cases = tool + irr

    llm = LLM(backend=args.backend, model=args.model)
    print("后端: %s" % llm)
    print("题目: %d 条（该调工具 %d / 不该调 %d）\n"
          % (len(cases),
             sum(1 for c in cases if c["group"] == "tool_required"),
             sum(1 for c in cases if c["group"] == "irrelevant")))

    summaries = []
    for gate_mode in [g.strip() for g in args.gates.split(",") if g.strip()]:
        print("=== 闸门: %s ===" % gate_mode)
        summaries.append(evaluate_gate(llm, gate_mode, cases, verbose=not args.quiet))
        print("")

    table = render_markdown(summaries)
    print(table)

    os.makedirs(OUT_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    detail_path = os.path.join(OUT_DIR, "eval-%s.json" % stamp)
    with open(detail_path, "w", encoding="utf-8") as f:
        json.dump({"model": llm.model, "backend": llm.backend, "summaries": summaries},
                  f, ensure_ascii=False, indent=2)
    md_path = os.path.join(OUT_DIR, "summary-%s.md" % stamp)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("# 工具调用闸门 A/B 结果\n\n%s\n" % table)
    print("\n明细: %s" % detail_path)
    print("汇总: %s" % md_path)


if __name__ == "__main__":
    main()
