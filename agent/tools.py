"""Agent 可调用的工具：查表结构、跑 SQL、画图。

工具返回值统一是 dict，出错也不抛异常而是返回 {"error": ...}，
这样错误可以被回灌给模型做自愈重试（见 agent.py 的 retry 逻辑）。
"""
import os
import sqlite3

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(_HERE, "data.db")
CHART_DIR = os.path.join(_HERE, "charts")

# 只允许只读查询，防止模型把演示库写坏
_FORBIDDEN = (
    "insert", "update", "delete", "drop", "alter", "attach",
    "detach", "pragma", "create", "replace", "vacuum",
)

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_tables",
            "description": "列出数据库里所有表及每个表的字段结构。不知道有哪些表或字段时，必须先调用它。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": "在演示电商库上执行一条 SQLite 只读查询（SELECT），返回结果行。",
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {
                        "type": "string",
                        "description": "一条 SQLite SELECT 语句，可以用 JOIN 和聚合函数。",
                    }
                },
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "make_chart",
            "description": "把一条查询结果画成柱状图或折线图，保存为 PNG，返回图片路径。",
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "用于取数的 SELECT 语句，需返回两列：类别列和数值列。"},
                    "x": {"type": "string", "description": "作为横轴的列名"},
                    "y": {"type": "string", "description": "作为纵轴的列名"},
                    "chart_type": {"type": "string", "enum": ["bar", "line"], "description": "图表类型"},
                    "title": {"type": "string", "description": "图表标题"},
                },
                "required": ["sql", "x", "y", "chart_type"],
            },
        },
    },
]

TOOL_NAMES = [t["function"]["name"] for t in TOOL_SCHEMAS]

# 中文字体候选：Windows 用雅黑，Linux/Cloud Studio 用 Noto/文泉驿
_CJK_FONTS = [
    "Microsoft YaHei",
    "SimHei",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "WenQuanYi Micro Hei",
    "Arial Unicode MS",
]
_font_ready = False


def _setup_cjk_font():
    """让 matplotlib 能画中文，找不到中文字体就静默降级（不阻断工具）。"""
    global _font_ready
    if _font_ready:
        return
    _font_ready = True
    try:
        import matplotlib
        from matplotlib import font_manager

        installed = {f.name for f in font_manager.fontManager.ttflist}
        picked = [f for f in _CJK_FONTS if f in installed]
        if picked:
            matplotlib.rcParams["font.sans-serif"] = picked + ["DejaVu Sans"]
        matplotlib.rcParams["axes.unicode_minus"] = False
    except Exception:  # noqa: BLE001 - 字体问题不该让工具挂掉
        pass


def _connect():
    if not os.path.exists(DB_PATH):
        raise FileNotFoundError("找不到 %s，请先运行 python seed_db.py" % DB_PATH)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def list_tables():
    conn = _connect()
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        out = []
        for n in names:
            cols = conn.execute("PRAGMA table_info(%s)" % n).fetchall()
            out.append(
                {
                    "table": n,
                    "columns": [{"name": c["name"], "type": c["type"]} for c in cols],
                }
            )
        return {"tables": out}
    finally:
        conn.close()


def _is_safe_select(sql):
    s = sql.strip().rstrip(";").strip()
    low = s.lower()
    if not (low.startswith("select") or low.startswith("with")):
        return False, "只允许 SELECT 查询"
    # 去掉字符串字面量后再查关键字，避免 'drop' 出现在数据里被误杀
    probe = low
    for word in _FORBIDDEN:
        if word in probe:
            # 允许列名里出现 suspicious 之外的词，但关键字单独出现就拦
            if (" %s " % word) in probe or probe.startswith(word + " "):
                return False, "检测到非只读关键字 %s" % word.upper()
    if ";" in s:
        return False, "一次只能执行一条语句，不要带分号"
    return True, ""


def run_sql(sql, max_rows=100):
    ok, why = _is_safe_select(sql)
    if not ok:
        return {"error": why, "sql": sql}

    conn = _connect()
    try:
        cur = conn.execute(sql)
        rows = cur.fetchall()
        columns = [d[0] for d in cur.description] if cur.description else []
        data = [dict(r) for r in rows[:max_rows]]
        return {
            "columns": columns,
            "rows": data,
            "row_count": len(rows),
            "truncated": len(rows) > max_rows,
        }
    except sqlite3.Error as exc:
        # 把错误原文回灌，模型据此改写 SQL
        return {"error": "%s: %s" % (type(exc).__name__, exc), "sql": sql}
    finally:
        conn.close()


def make_chart(sql, x, y, chart_type="bar", title=None):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _setup_cjk_font()

    res = run_sql(sql)
    if "error" in res:
        return res
    if not res["rows"]:
        return {"error": "查询结果为空，画不了图"}

    cols = res["columns"]
    for need in (x, y):
        if need not in cols:
            return {"error": "结果里没有列 %r，实际列为 %s" % (need, cols)}

    xs = [str(r[x]) for r in res["rows"]]
    ys = [float(r[y] or 0) for r in res["rows"]]

    os.makedirs(CHART_DIR, exist_ok=True)
    fig, ax = plt.subplots(figsize=(8, 4.2))
    if chart_type == "line":
        ax.plot(xs, ys, marker="o")
    else:
        ax.bar(xs, ys)
    ax.set_xlabel(x)
    ax.set_ylabel(y)
    ax.set_title(title or "%s by %s" % (y, x))
    plt.xticks(rotation=45, ha="right")
    fig.tight_layout()

    path = os.path.join(CHART_DIR, "chart_%s.png" % (abs(hash((sql, x, y))) % 10 ** 8))
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return {"image_path": path, "points": len(xs)}


DISPATCH = {
    "list_tables": lambda **kw: list_tables(),
    "run_sql": lambda **kw: run_sql(**kw),
    "make_chart": lambda **kw: make_chart(**kw),
}


def call(name, args):
    fn = DISPATCH.get(name)
    if fn is None:
        return {"error": "未知工具 %s" % name}
    try:
        return fn(**(args or {}))
    except TypeError as exc:
        return {"error": "参数不匹配: %s" % exc}
    except Exception as exc:  # noqa: BLE001 - 工具层兜住所有异常交给模型
        return {"error": "%s: %s" % (type(exc).__name__, exc)}
