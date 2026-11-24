import sqlite3

conn = sqlite3.connect("bookstore_wholesale.db")
cur = conn.cursor()
cur.execute("PRAGMA foreign_keys = ON;")

cur.executescript("""
CREATE TABLE IF NOT EXISTS BonusTiers (
    tier_id INTEGER PRIMARY KEY,
    tier_name VARCHAR(80) NOT NULL,
    centroid_r REAL NOT NULL,
    centroid_f REAL NOT NULL,
    centroid_m REAL NOT NULL,
    wholesale_disc DECIMAL(4,2) CHECK (wholesale_disc >= 0),
    cashback_pct DECIMAL(4,2) CHECK (cashback_pct >= 0),
    promo_action TEXT
);

CREATE TABLE IF NOT EXISTS Clients (
    client_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tier_id INTEGER REFERENCES BonusTiers(tier_id) ON DELETE SET NULL,
    company_name VARCHAR(150) NOT NULL,
    inn VARCHAR(12) NOT NULL UNIQUE,
    client_type VARCHAR(50),
    city VARCHAR(80),
    reg_date DATE,
    last_recency INTEGER,
    last_frequency INTEGER,
    last_monetary DECIMAL(12,2)
);

CREATE TABLE IF NOT EXISTS Orders (
    order_id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES Clients(client_id),
    order_date DATE NOT NULL,
    status VARCHAR(20) NOT NULL,
    discount_pct DECIMAL(4,2) DEFAULT 0,
    total_amount DECIMAL(12,2) CHECK (total_amount > 0)
);

CREATE TABLE IF NOT EXISTS ClusteringLogs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date DATETIME NOT NULL,
    period_days INTEGER NOT NULL,
    n_clusters INTEGER NOT NULL,
    wcss_inertia REAL NOT NULL,
    silhouette_score REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_client_status_date
    ON Orders(client_id, status, order_date);
CREATE INDEX IF NOT EXISTS idx_clients_tier
    ON Clients(tier_id);
""")

clients_data = [
    (1, "ООО «Книжный Мир»", "7704123456", "Книжная сеть", "Москва", "2025-01-10"),
    (2, "ООО «Фолиант-Опт»", "7801123456", "Книжная сеть", "Санкт-Петербург", "2025-02-15"),
    (3, "ООО «Читай-Центр»", "7705123456", "Книжная сеть", "Москва", "2025-03-01"),
    (4, "ИП Соколов А.В.", "540112345678", "Независимый магазин", "Новосибирск", "2025-04-12"),
    (5, "ООО «Азбука Книг»", "6602123456", "Независимый магазин", "Екатеринбург", "2025-05-18"),
    (6, "МАОУ «Гимназия № 14»", "6601123456", "Учебное заведение", "Екатеринбург", "2025-06-20"),
    (7, "ГБУК «Областная библиотека»", "5201123456", "Библиотека", "Нижний Новгород", "2025-07-05"),
    (8, "ИП Морозова Е.П.", "230112345678", "Независимый магазин", "Краснодар", "2025-08-11"),
]

cur.executemany(
    "INSERT OR IGNORE INTO Clients (client_id, company_name, inn, client_type, city, reg_date) VALUES (?, ?, ?, ?, ?, ?)",
    clients_data,
)

orders_data = [
    # VIP-партнеры (много заказов, большие суммы, недавно)
    (1, "2026-09-10", "paid", 290000.00),
    (1, "2026-10-15", "paid", 310000.00),
    (1, "2026-11-18", "shipped", 280000.00),
    (3, "2026-09-20", "paid", 260000.00),
    (3, "2026-10-25", "paid", 275000.00),
    (3, "2026-11-16", "paid", 305000.00),
    # Лояльные постоянные (средние чеки, регулярные покупки)
    (2, "2026-09-05", "paid", 150000.00),
    (2, "2026-11-08", "paid", 167000.00),
    (5, "2026-08-14", "shipped", 140000.00),
    (5, "2026-11-05", "paid", 155000.00),
    # Новички и разовые (недавно, 1-2 небольших заказа)
    (4, "2026-11-12", "shipped", 53000.00),
    (8, "2026-11-14", "paid", 48000.00),
    # Зона риска (давно покупали)
    (6, "2026-05-12", "paid", 64300.00),
    (7, "2026-04-28", "paid", 72000.00),
]

cur.executemany(
    "INSERT INTO Orders (client_id, order_date, status, total_amount) VALUES (?, ?, ?, ?)",
    orders_data,
)

conn.commit()
conn.close()
print("База данных bookstore_wholesale.db успешно создана.")
