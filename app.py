"""Gradio 演示界面：能同时看到「回答」和「它为什么这么干」。

刻意不用 gr.Chatbot（各版本消息格式不一致容易踩坑），
用 Markdown + Image 拼装，gradio 4.x / 5.x 都能跑。

    python app.py
    python app.py --share          # 生成临时公网链接
    python app.py --port 7860      # Cloud Studio 里配合端口预览
"""
import argparse
import json
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _ROOT)

import gradio as gr  # noqa: E402

from agent.agent import run  # noqa: E402
from agent.llm import LLM  # noqa: E402

LLM_CLIENT = None
HISTORY = []


def _trace_md(result):
    parts = []
    if result.gate:
        g = result.gate
        flag = "✅ 需要查库" if g.need_tools else "⛔ 无需查库"
        parts.append("**闸门判断**：%s（来源 `%s`）" % (flag, g.source))
        if g.reason:
            parts.append("> %s" % g.reason)
        parts.append("")

    if result.tool_calls:
        parts.append("**工具调用链**（%d 次）" % len(result.tool_calls))
        for i, tc in enumerate(result.tool_calls, 1):
            status = "成功" if tc.ok else "❌ 报错"
            parts.append("%d. `%s` — %s" % (i, tc.name, status))
            args = tc.args or {}
            if "sql" in args:
                parts.append("```sql\n%s\n```" % args["sql"])
            if "error" in tc.result:
                parts.append("```\n%s\n```" % tc.result["error"])
            elif "row_count" in tc.result:
                parts.append("返回 %d 行" % tc.result["row_count"])
        parts.append("")
    else:
        parts.append("**工具调用链**：无\n")

    if result.chart_path:
        parts.append("**图表**：已生成")
    parts.append("---")
    parts.append(
        "轮次 %d ｜ 耗时 %.2fs%s"
        % (
            result.turns,
            result.latency,
            "" if not result.error else " ｜ ⚠️ " + result.error,
        )
    )
    return "\n".join(parts)


def handle(question, gate_mode, show_history):
    global HISTORY
    if not question or not question.strip():
        return "请先输入问题。", "", None

    result = run(question, LLM_CLIENT, gate_mode=gate_mode, max_turns=6, history=[])

    answer = result.answer or "（没有产出回答）"
    if show_history:
        HISTORY.append((question, answer))
        HISTORY[:] = HISTORY[-5:]
        lines = []
        for q, a in HISTORY:
            lines.append("**Q：%s**\n\n%s\n" % (q, a))
        answer = "\n\n---\n\n".join(lines)

    return answer, _trace_md(result), result.chart_path or None


def build_ui():
    with gr.Blocks(title="数据查询 Agent（带工具调用闸门）") as demo:
        gr.Markdown(
            "# 数据查询 Agent · 带工具调用闸门\n"
            "问它电商经营数据（客户/商品/订单）。右侧会显示它**调了哪些工具、写了什么 SQL**。\n\n"
            "试试：`各品类销售总额占比是多少` ｜ `画一张每月销售额的折线图` ｜ `帮我查一下这家公司的股票价格`"
        )
        with gr.Row():
            with gr.Column(scale=3):
                question = gr.Textbox(
                    label="你的问题", placeholder="例如：深圳和北京的客户平均消费额差多少？", lines=2
                )
            with gr.Column(scale=1):
                gate_mode = gr.Radio(
                    choices=["llm", "rule", "off"],
                    value="llm",
                    label="闸门模式",
                    info="off=不加闸门（复现过度调用）",
                )
                show_hist = gr.Checkbox(label="显示最近 5 轮对话", value=False)
                submit = gr.Button("提问", variant="primary")

        with gr.Row():
            answer_box = gr.Markdown(label="回答")
            trace_box = gr.Markdown(label="执行过程")

        chart_box = gr.Image(label="图表", type="filepath", height=380)

        submit.click(
            handle,
            inputs=[question, gate_mode, show_hist],
            outputs=[answer_box, trace_box, chart_box],
        )
        question.submit(
            handle,
            inputs=[question, gate_mode, show_hist],
            outputs=[answer_box, trace_box, chart_box],
        )
    return demo


def main():
    global LLM_CLIENT
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7860)
    ap.add_argument("--host", default=None, help="Cloud Studio 里用 0.0.0.0")
    ap.add_argument("--share", action="store_true")
    ap.add_argument("--backend", default=None)
    ap.add_argument("--model", default=None)
    args = ap.parse_args()

    LLM_CLIENT = LLM(backend=args.backend, model=args.model)
    print("后端: %s" % LLM_CLIENT)

    host = args.host or os.environ.get("GRADIO_SERVER_NAME") or "127.0.0.1"
    port = args.port or int(os.environ.get("GRADIO_SERVER_PORT") or 7860)
    build_ui().launch(server_name=host, server_port=port, share=args.share)


if __name__ == "__main__":
    main()
