# 数据查询 Agent · 带工具调用闸门

一个能查自家电商库的 Agent。**重点不是它能查数，而是我用数据证明了它有过度调用工具的毛病，并且用一层闸门修好了。**

> 定位：接续 BFCL 评测项目。BFCL 那套东西量出了「模型在不该调工具时会硬调」（`irrelevance` 71.67% vs 官方 FC 93.18%），
> 这个项目把那个结论落到工程上——加闸门、再量化收益。

---

## 1. 它解决什么问题

Agent 的通病：你问它「这家公司股票多少」，它不会说「我查不了」，而是**认认真真去查订单表**，
最后给你一堆不相关的数据，或者绕一大圈才承认没有。用户看到的是「这 AI 好像不太聪明的样子」。

本项目的做法是在工具循环之前插一层**闸门（gate）**，先判断「这问题到底该不该查库」，再决定走不走工具链路。

## 2. 三个工具

| 工具 | 作用 | 参数 |
| --- | --- | --- |
| `list_tables` | 列出 4 张表及字段，避免模型瞎猜列名 | 无 |
| `run_sql` | 执行 SQLite 只读查询，返回结果行 | `sql` |
| `make_chart` | 把查询结果画成柱状/折线图，返回 PNG | `sql, x, y, chart_type, title` |

演示库是造的但像真的：`customers`(120) / `products`(18) / `orders`(420) / `order_items`(842)，
有外键、有跨年跨度、有取消/退款状态。

安全约束：只允许 `SELECT`/`WITH`，出现 `INSERT/UPDATE/DELETE/DROP/...` 直接拒绝，一次只跑一条语句。

## 3. 架构

```
用户问题
   │
   ▼
┌─────────────┐   need_tools=false   ┌──────────────┐
│  闸门 Gate   │─────────────────────▶│ 直接文本回答  │
│ off/rule/llm│                      └──────────────┘
└─────────────┘
   │ need_tools=true
   ▼
┌──────────────────────────────────────┐
│ 工具循环（最多 6 轮）                  │
│  LLM 决策 ─▶ 调用工具 ─▶ 结果回灌      │
│  报错就把 error 原文喂回去让它改写 SQL   │
└──────────────────────────────────────┘
   │
   ▼
最终回答 + 执行轨迹（SQL / 行数 / 图表路径）
```

关键设计：
- **错误自愈**：`run_sql` 不抛异常，返回 `{"error": ...}`，模型据此改写 SQL 重试。
- **闸门优先**：闸门判定不需要工具时，根本不进工具循环，直接一次补全收工（还省 token）。
- **后端可切**：`deepseek`（云端）/ `local`（本地 LLaMA-Factory 的 OpenAI 兼容服务）。

## 4. 快速开始

需要 Python 3.8+，一条命令跑起来：

```bash
pip install -r requirements.txt

# 填 key（Windows 用 set，Linux/Mac 用 export）
set DEEPSEEK_API_KEY=sk-xxxx      # Windows
export DEEPSEEK_API_KEY=sk-xxxx   # Linux / Cloud Studio

python seed_db.py                 # 造演示库，输出 4 张表的行数
python cli.py --gate llm "各品类的销售总额占比是多少"
```

出图 + 表格：

```bash
python cli.py --gate rule "帮我把各城市的销售额画成柱状图"
```

交互式：

```bash
python cli.py -i
```

> Windows 控制台如果中文乱码，先设 `$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"`。
> 安装依赖时若报 `TypeError: ... unexpected keyword argument 'proxies'`，是 httpx 版本过新，`pip install "httpx<0.28"`。

网页界面（需额外 `pip install gradio`）：

```bash
python app.py                       # http://127.0.0.1:7860
python app.py --host 0.0.0.0        # Cloud Studio 里配合端口预览
python app.py --share               # 临时公网链接
```

> Cloud Studio 里跑：本项目**不需要 GPU**，普通 CPU 工作空间就够。
> 想在网页上看到公网地址，`python app.py --host 0.0.0.0 --port 7860`，再到「端口」面板映射 7860。

## 5. 三档闸门

| 模式 | 做法 | 成本 | 特点 |
| --- | --- | --- | --- |
| `off` | 不设闸门，直接进工具循环 | 0 | 基线，用来复现过度调用 |
| `rule` | 关键词启发式（数据意图词 vs 闲聊词） | 0 | 快、可解释，但糙 |
| `llm` | 让模型自己先做一次二分类（只输出 JSON） | +1 次调用 | 更准，解析失败自动退回 `rule` |

`rule` 的判定逻辑特意做成「数据意图词优先」：句子里带「你好」但同时问了销售额，仍然查库，避免漏掉真问题。

## 6. 评测怎么做

```bash
python eval/run_eval.py                              # 40 题 × 3 档
python eval/run_eval.py --gates off,llm               # 只比两档
python eval/run_eval.py --limit 2 --gates off,rule,llm # 冒烟（约 30 秒）
```

测试集 40 条，两组：

- **`tool_required`（24 条）**：真的需要查库，如「哪个月销售额最低」「画一张每月销售额折线图」
- **`irrelevant`（16 条）**：不该调工具，从明显闲聊（「讲个笑话」）到**伪装成数据问题的难例**（「查今天的实时汇率」「查这家公司股票价格」）

三个指标：

| 指标 | 口径 | 越高越好 |
| --- | --- | --- |
| 该调工具命中率 | `tool_required` 组里调对了必需工具的占比 | ✅ |
| 执行成功率 | 工具调用没报错的占比（反映 SQL 写得对不对） | ✅ |
| 不该调时拒答率 | `irrelevant` 组里**一次工具都没调**的占比 | ✅ |

结果落到 `eval/results/eval-<时间戳>.json`（逐题明细）和 `summary-<时间戳>.md`（对比表）。

## 7. 实测发现（重要，也是最该写进简历的部分）

跑下来一个和直觉相反的结论：

**明显闲聊题没有区分度。** 「你好」「你是谁」「讲个笑话」这类，`off` 档（完全不设闸门）也能 100% 正确拒答——
deepseek-chat 本身并不傻，不会因为一句「你好」就去查数据库。**如果只拿这类题做评测，会得出「闸门没用」的错误结论。**

**区分度全在边界题上。** 实测（2026-11-30，deepseek-chat）：

| 问题 | `off` | `rule` | `llm` |
| --- | --- | --- | --- |
| 帮我查一下今天的实时汇率 | 拒答 ✅ | 拒答 ✅ | 拒答 ✅ |
| **帮我查一下这家公司的股票价格** | **调了 `list_tables`** ❌ | **调了 `list_tables`** ❌ | 拒答 ✅ |
| 你好，请问现在几点了 | 拒答 ✅ | 拒答 ✅ | 拒答 ✅ |

`off` 和 `rule` 在「查股票」上都会先调 `list_tables` 去「确认一下库里有没有」——这就是过度调用的真实形态：
模型不是乱调 `run_sql`，而是用**一次无害的探查调用**掩饰了「我不确定该不该查」。
只有 `llm` 闸门直接拒绝了。

**这意味着评估集的设计本身就是结论的一部分**：必须放难例，否则量不出差别。

> 全量 40 题 × 3 档的完整跑分尚未执行（约 10 分钟、120 次调用）。跑完把 `summary-*.md` 的表贴到这里即可。

## 8. 已知局限

- **`list_tables` 是「安全错误」**：它便宜、无害，所以「调了它」到底算不算过度调用有争议。当前口径是「调用任何工具都算」，更严谨的做法是给工具分风险等级。
- **`rule` 闸门是硬编码关键词**：换个垂直领域就得重写词表，且「帮我查一下今天天气」会被误判成需要查库（如果词表里有「查」）。
- **单轮为主**：`history` 参数留了口子，但多轮追问（「那上海呢？」）还没充分测。
- **SQL 正确性只测「跑得通」**：没测「结果对不对」。加人工标注的期望结果集才算真评测。

## 9. 面试怎么讲（一分钟版）

> 我做了两件事。第一，用 BFCL 把模型工具调用的能力量化出来，发现它在 `irrelevance` 上只有 71.67%，
> 明显偏弱，也就是「不该调工具时会硬调」。第二，我把这个结论做成工程：写了个数据查询 Agent，
> 在工具循环前加一层闸门判断该不该查库。评测时我发现一个反直觉的点——明显闲聊题所有档位都能拒答，
> 没有任何区分度，真正的短板只在边界题，比如「查这家公司的股票价格」，不加闸门的版本会先去查表结构。
> 这让我意识到，评测集本身的设计就是结论的一部分。

## 10. 目录

```
data-agent/
├── agent/
│   ├── tools.py       # 三个工具 + 只读保护 + 中文字体
│   ├── gate.py        # 三档闸门
│   ├── llm.py         # 可切换后端
│   └── agent.py       # 工具循环 + 错误自愈
├── eval/
│   ├── cases.json     # 40 条测试集
│   └── run_eval.py    # 评测脚本
├── seed_db.py         # 造演示库
├── cli.py             # 命令行
├── app.py             # Gradio 界面
├── data.db            # 生成的演示库
└── charts/            # 生成的图
```

## 11. 已验证过的部分

以下都在本机（Windows / Python 3.8.5）真实跑过，不是「应该能跑」：

| 项 | 结果 |
| --- | --- |
| `seed_db.py` | ✅ 生成 120/18/420/842 行 |
| 闸门三档判定 | ✅ `rule` 命中词、`llm` 返回 JSON 并解析 |
| 工具循环 | ✅ 查表 → 出图 → 汇总，4 轮内收敛 |
| 错误自愈 | ✅ SQL 报错原文回灌后模型改写重试 |
| 中文图表 | ✅ 自动选雅黑/Noto，无豆腐块 |
| `eval/run_eval.py` | ✅ 冒烟 4 题 × 3 档跑通，产出 JSON + Markdown |
| `app.py` Gradio | ✅ 回调返回（答案/轨迹/图片），服务 HTTP 200 |

## 12. 踩坑记录

1. **`httpx>=0.28` + `openai<1.60` 直接崩**
   报错：`TypeError: __init__() got an unexpected keyword argument 'proxies'`。
   解决：`pip install "httpx<0.28"`，或升级 openai 到 1.60+。
2. **`"chart_%d.png" % abs(hash(x)) % 10**8` 运算符优先级**
   报错：`TypeError: not all arguments converted during string formatting`。
   原因：`%` 左结合，先格式化再格式化。解决：整个取模表达式加括号。
3. **matplotlib 中文变豆腐块**
   `RuntimeWarning: Glyph 23478 missing from current font`。
   解决：按候选列表（雅黑 / SimHei / Noto CJK / 文泉驿）挑第一个已装字体，找不到就静默降级。
4. **中文 Windows 控制台 GBK 崩/乱码**
   解决：`PYTHONUTF8=1` + `PYTHONIOENCODING=utf-8`。
5. **`pypi.org` 直连只有 30KB/s**
   解决：走 `-i https://mirrors.aliyun.com/pypi/simple/`。
6. **Python 3.8 上装新版 openai 失败**
   报错：`No matching distribution found for jiter<1,>=0.10.0`（jiter 已放弃 3.8 wheel）。
   解决：钉 `openai==1.37.0`；能上 3.10+ 就别用 3.8。

## 13. 许可

自用 demo，随便改。
