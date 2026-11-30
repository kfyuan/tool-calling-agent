"""Agent 主循环：闸门 → 工具调用 → 观察结果 → 再决策，直到收敛或触顶。"""
import json
import time

from . import gate as gate_mod
from . import tools

SYSTEM_PROMPT = """你是一个数据分析助手，服务对象是电商公司的运营同学。

规则：
1. 需要查数据库时，先调用 list_tables 确认表结构和字段名，不要凭空猜列名。
2. 写 SQLite 的 SELECT 查询；只读，禁止增删改。
3. 如果 run_sql 返回 error，请仔细读报错，修正 SQL 后重试，不要原样重发。
4. 用户要图上展示时，用 make_chart 出图。
5. 用户只是打招呼或问与数据无关的问题时，直接回答，不要调用工具。
6. 最终回答用中文，简洁，把关键数字带上；不要复述 SQL。"""

MAX_TOOL_RESULT_CHARS = 4000


class ToolCallRecord(object):
    def __init__(self, name, args, ok, result):
        self.name = name
        self.args = args
        self.ok = ok
        self.result = result

    def to_dict(self):
        return {"name": self.name, "args": self.args, "ok": self.ok}


class AgentResult(object):
    def __init__(self):
        self.answer = ""
        self.tool_calls = []
        self.turns = 0
        self.gate = None
        self.latency = 0.0
        self.error = None
        self.chart_path = None

    @property
    def tool_names(self):
        return [c.name for c in self.tool_calls]

    @property
    def had_tool_error(self):
        return any(not c.ok for c in self.tool_calls)

    def to_dict(self):
        return {
            "answer": self.answer,
            "tool_calls": [c.to_dict() for c in self.tool_calls],
            "turns": self.turns,
            "gate": self.gate.to_dict() if self.gate else None,
            "latency": round(self.latency, 2),
            "error": self.error,
            "chart_path": self.chart_path,
        }


def _truncate(payload):
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return text
    return text[:MAX_TOOL_RESULT_CHARS] + " ...(结果过长已截断)"


def run(question, llm, gate_mode="llm", max_turns=6, use_tools=True, history=None):
    """跑一次完整问答。返回 AgentResult。"""
    started = time.time()
    result = AgentResult()

    result.gate = gate_mod.decide(gate_mode, question, llm if gates_needs_llm(gate_mode) else None)

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": question})

    # 闸门判定不需要工具：直接一次文本补全收工
    if use_tools is False or not result.gate.need_tools:
        try:
            result.answer = llm.complete(messages)
        except Exception as exc:  # noqa: BLE001
            result.error = "%s: %s" % (type(exc).__name__, exc)
        result.latency = time.time() - started
        return result

    for turn in range(1, max_turns + 1):
        result.turns = turn
        try:
            resp = llm.chat(messages, tools=tools.TOOL_SCHEMAS)
        except Exception as exc:  # noqa: BLE001
            result.error = "%s: %s" % (type(exc).__name__, exc)
            break

        msg = resp.choices[0].message

        if not getattr(msg, "tool_calls", None):
            result.answer = msg.content or ""
            break

        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ],
            }
        )

        for tc in msg.tool_calls:
            name = tc.function.name
            try:
                args = json.loads(tc.function.arguments or "{}")
            except ValueError:
                args = {}
                payload = {"error": "arguments 不是合法 JSON: %s" % tc.function.arguments}
                result.tool_calls.append(ToolCallRecord(name, args, False, payload))
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": _truncate(payload),
                    }
                )
                continue

            payload = tools.call(name, args)
            ok = "error" not in payload
            result.tool_calls.append(ToolCallRecord(name, args, ok, payload))
            if payload.get("image_path"):
                result.chart_path = payload["image_path"]

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": _truncate(payload),
                }
            )

        if turn == max_turns and not result.answer:
            # 触顶时逼它给个说法，避免返回空
            messages.append(
                {
                    "role": "user",
                    "content": "工具调用轮次已到上限，请基于目前拿到的信息直接给出最终回答。",
                }
            )
            try:
                result.answer = llm.complete(messages)
            except Exception as exc:  # noqa: BLE001
                result.error = "%s: %s" % (type(exc).__name__, exc)

    result.latency = time.time() - started
    if not result.answer and not result.error:
        result.error = "达到最大轮次仍未产出最终回答"
    return result


def gates_needs_llm(mode):
    return (mode or "").lower() == "llm"
