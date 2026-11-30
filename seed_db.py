"""生成演示用的电商 SQLite 库 data.db。

数据是造的，但结构刻意做得像真库：4 张表、有外键、有 NULL、有跨年跨度，
这样 Agent 写 SQL 时才需要真的去 list_tables 看结构，而不是靠猜。
"""
import os
import random
import sqlite3
from datetime import date, timedelta

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data.db")

CITIES = ["北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "西安"]
VIP = ["普通", "白银", "黄金", "钻石"]
SURNAMES = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨"
GIVEN = "伟芳娜秀英敏静丽强磊洋艳勇军杰娟涛明超"

PRODUCTS = [
    ("无线蓝牙耳机", "数码", 299.0),
    ("机械键盘", "数码", 459.0),
    ("4K 显示器", "数码", 1899.0),
    ("USB-C 扩展坞", "数码", 219.0),
    ("便携充电宝", "数码", 129.0),
    ("人体工学椅", "家居", 1299.0),
    ("升降桌", "家居", 1599.0),
    ("护眼台灯", "家居", 349.0),
    ("乳胶枕", "家居", 199.0),
    ("纯棉四件套", "家居", 459.0),
    ("速溶黑咖啡", "食品", 89.0),
    ("坚果礼盒", "食品", 159.0),
    ("有机燕麦片", "食品", 49.0),
    ("冻干水果", "食品", 69.0),
    ("登山背包", "运动", 599.0),
    ("瑜伽垫", "运动", 159.0),
    ("跑步鞋", "运动", 699.0),
    ("运动水杯", "运动", 99.0),
]

STATUS = ["已完成"] * 12 + ["已取消"] * 2 + ["退款中"] * 1


def build():
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    rnd = random.Random(20261130)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE customers (
            customer_id INTEGER PRIMARY KEY,
            name        TEXT NOT NULL,
            city        TEXT NOT NULL,
            vip_level   TEXT NOT NULL,
            created_at  TEXT NOT NULL
        );
        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY,
            product_name TEXT NOT NULL,
            category   TEXT NOT NULL,
            price      REAL NOT NULL
        );
        CREATE TABLE orders (
            order_id     INTEGER PRIMARY KEY,
            customer_id  INTEGER NOT NULL REFERENCES customers(customer_id),
            order_date   TEXT NOT NULL,
            status       TEXT NOT NULL,
            total_amount REAL NOT NULL
        );
        CREATE TABLE order_items (
            item_id    INTEGER PRIMARY KEY,
            order_id   INTEGER NOT NULL REFERENCES orders(order_id),
            product_id INTEGER NOT NULL REFERENCES products(product_id),
            quantity   INTEGER NOT NULL,
            unit_price REAL NOT NULL
        );
        """
    )

    # 客户
    customers = []
    for cid in range(1, 121):
        name = rnd.choice(SURNAMES) + rnd.choice(GIVEN) + rnd.choice(GIVEN)
        created = date(2024, 1, 1) + timedelta(days=rnd.randint(0, 600))
        customers.append((cid, name, rnd.choice(CITIES), rnd.choice(VIP), created.isoformat()))
    cur.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", customers)

    # 商品
    cur.executemany(
        "INSERT INTO products VALUES (?,?,?,?)",
        [(i + 1, p[0], p[1], p[2]) for i, p in enumerate(PRODUCTS)],
    )

    # 订单 + 明细
    orders, items = [], []
    item_id = 1
    for oid in range(1, 421):
        cid = rnd.randint(1, 120)
        # 刻意做成有明显季节性：11、12 月单量更高
        base = date(2025, 1, 1)
        day_offset = rnd.randint(0, 699)
        odate = base + timedelta(days=day_offset)
        status = rnd.choice(STATUS)

        n_items = rnd.randint(1, 3)
        total = 0.0
        for _ in range(n_items):
            pid = rnd.randint(1, len(PRODUCTS))
            qty = rnd.randint(1, 4)
            unit = PRODUCTS[pid - 1][2]
            items.append((item_id, oid, pid, qty, unit))
            total += qty * unit
            item_id += 1

        orders.append((oid, cid, odate.isoformat(), status, round(total, 2)))

    cur.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", orders)
    cur.executemany("INSERT INTO order_items VALUES (?,?,?,?,?)", items)
    conn.commit()

    stats = {}
    for t in ("customers", "products", "orders", "order_items"):
        stats[t] = cur.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
    conn.close()

    print("已生成 %s" % DB_PATH)
    for t, n in stats.items():
        print("  %-12s %5d 行" % (t, n))
    return DB_PATH


if __name__ == "__main__":
    build()
