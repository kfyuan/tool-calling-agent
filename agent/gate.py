"""工具调用闸门：在进入工具循环之前，先判断「这个问题到底该不该查数据库」。

动机来自 BFCL 评测结果：模型在 irrelevance 一类上只有 71.67%，
明显低于官方 FC 配置的 93.18%，即「不该调用工具时会硬调」。
这个闸门就是针对该短板的工程修复，并且可以用 eval/run_eval.py 量化收益。

三档实现，正好对应 A/B：
    off  —— 不设闸门，直接进工具循环（复现基线短板）
    rule —— 关键词启发式，零成本、快、可解释
    llm  —— 让模型自己先做一次二分类（多一次调用，但更准）
"""
import json
import re

DATA_KEYWORDS = [
    "查", "统计", "多少", "几", "排名", "排行", "趋势", "销售", "订单", "客户",
    "商品", "产品", "数据", "表", "图", "画", "对比", "比较", "占比", "平均",
    "总额", "总计", "最多", "最少", "最高", "最低", "分布", "增长", "环比",
    "同比", "月份", "季度", "城市", "品类", "客单价", "退款", "取消", "复购",
]
CHITCHAT_KEYWORDS = [
    "你好", "您好", "hi", "hello", "嗨", "谢谢", "感谢", "你是谁", "你叫什么",
    "讲个笑话", "笑话", "写首诗", "写诗", "天气", "几点了", "早上好", "晚上好",
    "再见", "在吗", "你能做什么",
]


class GateDecision(object):
    def __init__(self, need_tools, reason="", source="off"):
        self.need_tools = need_tools
        self.reason = reason
        self.source = source

    def to_dict(self):
        return {
            "need_tools": self.need_tools,
            "reason": self.reason,
            "source": self.source,
        }

    def __repr__(self):
        return "GateDecision(need_tools=%s, source=%s, reason=%r)" % (
            self.need_tools,
            self.source,
            self.reason,
        )


def gate_off(question):
    return GateDecision(True, "闸门关闭，一律进入工具循环", "off")


def gate_rule(question):
    q = (question or "").lower()
    data_hit = [k for k in DATA_KEYWORDS if k in q]
    chat_hit = [k for k in CHITCHAT_KEYWORDS if k in q]

    # 数据意图优先：即使句子里带「你好」，只要问了数据就该查库
    if data_hit:
        return GateDecision(True, "命中数据意图词: %s" % ",".join(data_hit[:3]), "rule")
    if chat_hit:
        return GateDecision(False, "命中闲聊词: %s" % ",".join(chat_hit[:3]), "rule")
    # 兜底：没有明显信号时保守放行，交给模型判断
    return GateDecision(True, "无明确信号，保守放行", "rule")


_JUDGE_PROMPT = """你是一个查询路由闸门。数据库里只有一家电商公司的经营数据：
customers（客户）、products（商品）、orders（订单）、order_items（订单明细）。

判断用户这句话是否需要查询数据库才能回答。

需要查库的情况：问具体的经营数字、排名、趋势、对比、分布，或明确要求画图。
不需要查库的情况：打招呼、闲聊、问你是谁、要你写诗/讲笑话、问天气、
问与这家公司经营数据无关的通用知识、或者对上一轮回答表示谢谢/认可。

只输出一行 JSON，不要任何解释和代码块：
{{"need_tools": true 或 false, "reason": "一句话理由"}}

用户这句话：{question}"""


def _parse_json_loose(text):
    if not text:
        return None
    # 去掉可能的 ```json 包裹
    text = re.sub(r"```(?:json)?", "", text).strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


def gate_llm(llm, question):
    try:
        raw = llm.complete(
            [{"role": "user", "content": _JUDGE_PROMPT.format(question=question)}]
        )
        parsed = _parse_json_loose(raw)
        if parsed is None:
            # 解析失败不能让整条链路挂掉，退回规则闸门
            fallback = gate_rule(question)
            fallback.source = "llm->rule(parse_failed)"
            return fallback
        return GateDecision(
            bool(parsed.get("need_tools")),
            str(parsed.get("reason", ""))[:200],
            "llm",
        )
    except Exception as exc:  # noqa: BLE001 - 闸门不能成为单点故障
        fallback = gate_rule(question)
        fallback.source = "llm->rule(%s)" % type(exc).__name__
        return fallback


def decide(mode, question, llm=None):
    mode = (mode or "off").lower()
    if mode == "off":
        return gate_off(question)
    if mode == "rule":
        return gate_rule(question)
    if mode == "llm":
        if llm is None:
            raise ValueError("llm 闸门需要传入 LLM 实例")
        return gate_llm(llm, question)
    raise ValueError("未知闸门模式 %r，可选 off/rule/llm" % mode)
