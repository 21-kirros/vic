import sqlite3
import sys
import tkinter as tk
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import pandas as pd

from clustering_module import (
    evaluate_optimal_k,
    extract_rfm_dataset,
    preprocess_rfm_features,
    run_kmeans_segmentation,
    save_results_to_db_and_excel,
)


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


class BookstoreApp(tk.Tk):
    def __init__(self, db_name: str = "bookstore_wholesale.db"):
        super().__init__()
        self.base_dir = get_base_dir()
        self.db_path = str(self.base_dir / db_name)

        self.title("ИС Оптовый книжный магазин — RFM-сегментация и лояльность")
        self.geometry("1080x680")
        self.minsize(920, 580)

        self.last_segmented_df = None
        self.last_tiers_df = None
        self.last_quality_info = None
        self.last_period_days = 365

        self._init_db()
        self._build_ui()
        self.refresh_clients()
        self.refresh_orders()
        self.refresh_bonuses()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            cur = conn.cursor()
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

            # Если база новая и пустая — добавляем тестовые данные
            count = cur.execute("SELECT COUNT(*) FROM Clients").fetchone()[0]
            if count == 0:
                cur.executemany(
                    "INSERT INTO Clients (client_id, company_name, inn, client_type, city, reg_date) VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (1, "ООО «Книжный Мир»", "7704123456", "Книжная сеть", "Москва", "2025-01-10"),
                        (2, "ООО «Фолиант-Опт»", "7801123456", "Книжная сеть", "Санкт-Петербург", "2025-02-15"),
                        (3, "ООО «Читай-Центр»", "7705123456", "Книжная сеть", "Москва", "2025-03-01"),
                        (4, "ИП Соколов А.В.", "540112345678", "Независимый магазин", "Новосибирск", "2025-04-12"),
                        (5, "ООО «Азбука Книг»", "6602123456", "Независимый магазин", "Екатеринбург", "2025-05-18"),
                        (6, "МАОУ «Гимназия № 14»", "6601123456", "Учебное заведение", "Екатеринбург", "2025-06-20"),
                        (7, "ГБУК «Областная библиотека»", "5201123456", "Библиотека", "Нижний Новгород", "2025-07-05"),
                        (8, "ИП Морозова Е.П.", "230112345678", "Независимый магазин", "Краснодар", "2025-08-11"),
                    ],
                )
                cur.executemany(
                    "INSERT INTO Orders (client_id, order_date, status, total_amount) VALUES (?, ?, ?, ?)",
                    [
                        (1, "2026-09-10", "paid", 290000.00),
                        (1, "2026-10-15", "paid", 310000.00),
                        (1, "2026-11-18", "shipped", 280000.00),
                        (3, "2026-09-20", "paid", 260000.00),
                        (3, "2026-10-25", "paid", 275000.00),
                        (3, "2026-11-16", "paid", 305000.00),
                        (2, "2026-09-05", "paid", 150000.00),
                        (2, "2026-11-08", "paid", 167000.00),
                        (5, "2026-08-14", "shipped", 140000.00),
                        (5, "2026-11-05", "paid", 155000.00),
                        (4, "2026-11-12", "shipped", 53000.00),
                        (8, "2026-11-14", "paid", 48000.00),
                        (6, "2026-05-12", "paid", 64300.00),
                        (7, "2026-04-28", "paid", 72000.00),
                    ],
                )
            conn.commit()

    def _build_ui(self) -> None:
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        self.tab_clients = ttk.Frame(self.notebook)
        self.tab_orders = ttk.Frame(self.notebook)
        self.tab_rfm = ttk.Frame(self.notebook)
        self.tab_bonuses = ttk.Frame(self.notebook)

        self.notebook.add(self.tab_clients, text="Покупатели")
        self.notebook.add(self.tab_orders, text="Заказы")
        self.notebook.add(self.tab_rfm, text="RFM-кластеризация")
        self.notebook.add(self.tab_bonuses, text="Бонусы")

        self._build_clients_tab()
        self._build_orders_tab()
        self._build_rfm_tab()
        self._build_bonuses_tab()

    def _build_clients_tab(self) -> None:
        form = ttk.LabelFrame(self.tab_clients, text="Карточка контрагента (Clients)", padding=10)
        form.pack(fill=tk.X, padx=8, pady=8)

        ttk.Label(form, text="Компания:").grid(row=0, column=0, sticky=tk.W, padx=4, pady=4)
        self.ent_company = ttk.Entry(form, width=32)
        self.ent_company.grid(row=0, column=1, sticky=tk.W, padx=4, pady=4)

        ttk.Label(form, text="ИНН (10 или 12 цифр):").grid(row=0, column=2, sticky=tk.W, padx=4, pady=4)
        self.ent_inn = ttk.Entry(form, width=18)
        self.ent_inn.grid(row=0, column=3, sticky=tk.W, padx=4, pady=4)

        ttk.Label(form, text="Тип клиента:").grid(row=1, column=0, sticky=tk.W, padx=4, pady=4)
        self.cmb_client_type = ttk.Combobox(
            form,
            width=29,
            state="readonly",
            values=["Книжная сеть", "Независимый магазин", "Учебное заведение", "Библиотека"],
        )
        self.cmb_client_type.current(0)
        self.cmb_client_type.grid(row=1, column=1, sticky=tk.W, padx=4, pady=4)

        ttk.Label(form, text="Город:").grid(row=1, column=2, sticky=tk.W, padx=4, pady=4)
        self.ent_city = ttk.Entry(form, width=18)
        self.ent_city.insert(0, "Москва")
        self.ent_city.grid(row=1, column=3, sticky=tk.W, padx=4, pady=4)

        ttk.Button(form, text="+ Сохранить в БД", command=self.add_client).grid(
            row=1, column=4, padx=12, pady=4
        )

        cols = ("id", "company", "inn", "type", "city", "tier", "r", "f", "m")
        self.tree_clients = ttk.Treeview(self.tab_clients, columns=cols, show="headings", height=16)
        headers = {
            "id": "ID",
            "company": "Наименование",
            "inn": "ИНН",
            "type": "Тип",
            "city": "Город",
            "tier": "Уровень (tier_id)",
            "r": "R (дн.)",
            "f": "F (зак.)",
            "m": "M (руб.)",
        }
        for c in cols:
            self.tree_clients.heading(c, text=headers[c])
            self.tree_clients.column(c, width=110 if c != "company" else 220, anchor=tk.W)
        self.tree_clients.column("id", width=50, anchor=tk.CENTER)
        self.tree_clients.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

    def add_client(self) -> None:
        company = self.ent_company.get().strip()
        inn = self.ent_inn.get().strip()
        client_type = self.cmb_client_type.get().strip()
        city = self.ent_city.get().strip()

        if not company:
            messagebox.showwarning("Проверка", "Укажите наименование организации.")
            return
        if not inn.isdigit() or len(inn) not in (10, 12):
            messagebox.showwarning("Проверка", "ИНН должен состоять из 10 или 12 цифр.")
            return

        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO Clients (company_name, inn, client_type, city, reg_date)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (company, inn, client_type, city, date.today().isoformat()),
                )
                conn.commit()
            self.ent_company.delete(0, tk.END)
            self.ent_inn.delete(0, tk.END)
            self.refresh_clients()
            messagebox.showinfo("Готово", "Контрагент сохранён в БД.")
        except sqlite3.IntegrityError:
            messagebox.showerror("Ошибка БД", "Контрагент с таким ИНН уже существует.")

    def refresh_clients(self) -> None:
        for row in self.tree_clients.get_children():
            self.tree_clients.delete(row)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT client_id, company_name, inn, client_type, city,
                       COALESCE(CAST(tier_id AS TEXT), '—'),
                       COALESCE(CAST(last_recency AS TEXT), '—'),
                       COALESCE(CAST(last_frequency AS TEXT), '—'),
                       COALESCE(PRINTF('%.2f', last_monetary), '—')
                FROM Clients
                ORDER BY client_id
                """
            ).fetchall()
        for r in rows:
            self.tree_clients.insert("", tk.END, values=r)

    def _build_orders_tab(self) -> None:
        top = ttk.LabelFrame(self.tab_orders, text="Новый оптовый заказ (Orders)", padding=10)
        top.pack(fill=tk.X, padx=8, pady=8)

        ttk.Label(top, text="ID клиента:").grid(row=0, column=0, sticky=tk.W, padx=4, pady=4)
        self.ent_order_client_id = ttk.Entry(top, width=10)
        self.ent_order_client_id.insert(0, "1")
        self.ent_order_client_id.grid(row=0, column=1, sticky=tk.W, padx=4, pady=4)

        ttk.Label(top, text="Дата (ГГГГ-ММ-ДД):").grid(row=0, column=2, sticky=tk.W, padx=4, pady=4)
        self.ent_order_date = ttk.Entry(top, width=14)
        self.ent_order_date.insert(0, date.today().isoformat())
        self.ent_order_date.grid(row=0, column=3, sticky=tk.W, padx=4, pady=4)

        ttk.Label(top, text="Статус:").grid(row=0, column=4, sticky=tk.W, padx=4, pady=4)
        self.cmb_order_status = ttk.Combobox(
            top, width=12, state="readonly", values=["paid", "shipped", "pending"]
        )
        self.cmb_order_status.current(0)
        self.cmb_order_status.grid(row=0, column=5, sticky=tk.W, padx=4, pady=4)

        ttk.Label(top, text="Сумма (руб.):").grid(row=0, column=6, sticky=tk.W, padx=4, pady=4)
        self.ent_order_amount = ttk.Entry(top, width=14)
        self.ent_order_amount.grid(row=0, column=7, sticky=tk.W, padx=4, pady=4)

        ttk.Button(top, text="Добавить заказ", command=self.add_order).grid(row=0, column=8, padx=10)

        flt = ttk.Frame(self.tab_orders)
        flt.pack(fill=tk.X, padx=8, pady=(0, 4))
        ttk.Label(flt, text="Фильтр по статусу:").pack(side=tk.LEFT, padx=(0, 6))
        self.cmb_filter_status = ttk.Combobox(
            flt, width=14, state="readonly", values=["все", "paid", "shipped", "pending"]
        )
        self.cmb_filter_status.current(0)
        self.cmb_filter_status.pack(side=tk.LEFT)
        self.cmb_filter_status.bind("<<ComboboxSelected>>", lambda _e: self.refresh_orders())

        cols = ("order_id", "client_id", "company", "order_date", "status", "total_amount")
        self.tree_orders = ttk.Treeview(self.tab_orders, columns=cols, show="headings", height=16)
        titles = {
            "order_id": "ID заказа",
            "client_id": "ID клиента",
            "company": "Покупатель",
            "order_date": "Дата",
            "status": "Статус",
            "total_amount": "Сумма (руб.)",
        }
        for c in cols:
            self.tree_orders.heading(c, text=titles[c])
            self.tree_orders.column(c, width=130 if c != "company" else 260, anchor=tk.W)
        self.tree_orders.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

    def add_order(self) -> None:
        try:
            client_id = int(self.ent_order_client_id.get().strip())
            amount = float(self.ent_order_amount.get().strip().replace(",", "."))
            order_date = self.ent_order_date.get().strip()
            status = self.cmb_order_status.get().strip()
            if amount <= 0:
                raise ValueError("Сумма должна быть больше 0.")
        except ValueError as exc:
            messagebox.showwarning("Проверка", f"Некорректные данные заказа: {exc}")
            return

        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO Orders (client_id, order_date, status, total_amount)
                    VALUES (?, ?, ?, ?)
                    """,
                    (client_id, order_date, status, amount),
                )
                conn.commit()
            self.ent_order_amount.delete(0, tk.END)
            self.refresh_orders()
            messagebox.showinfo("Готово", "Заказ добавлен в БД.")
        except sqlite3.IntegrityError:
            messagebox.showerror("Ошибка БД", f"Клиент с ID={client_id} не найден.")

    def refresh_orders(self) -> None:
        for row in self.tree_orders.get_children():
            self.tree_orders.delete(row)
        status_filter = self.cmb_filter_status.get() if hasattr(self, "cmb_filter_status") else "все"
        sql = """
            SELECT o.order_id, o.client_id, c.company_name, o.order_date, o.status, PRINTF('%.2f', o.total_amount)
            FROM Orders o
            JOIN Clients c ON c.client_id = o.client_id
        """
        params = ()
        if status_filter and status_filter != "все":
            sql += " WHERE o.status = ?"
            params = (status_filter,)
        sql += " ORDER BY o.order_id DESC"

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        for r in rows:
            self.tree_orders.insert("", tk.END, values=r)

    def _build_rfm_tab(self) -> None:
        ctrl = ttk.LabelFrame(self.tab_rfm, text="Параметры интеллектуального анализа", padding=10)
        ctrl.pack(fill=tk.X, padx=8, pady=8)

        ttk.Label(ctrl, text="Дата расчёта:").grid(row=0, column=0, sticky=tk.W, padx=4, pady=4)
        self.ent_ref_date = ttk.Entry(ctrl, width=12)
        self.ent_ref_date.insert(0, "2026-11-24")
        self.ent_ref_date.grid(row=0, column=1, sticky=tk.W, padx=4, pady=4)

        ttk.Label(ctrl, text="Период (дней):").grid(row=0, column=2, sticky=tk.W, padx=4, pady=4)
        self.cmb_period = ttk.Combobox(ctrl, width=8, state="readonly", values=["180", "365", "730"])
        self.cmb_period.current(1)
        self.cmb_period.grid(row=0, column=3, sticky=tk.W, padx=4, pady=4)

        ttk.Label(ctrl, text="Кластеров k:").grid(row=0, column=4, sticky=tk.W, padx=4, pady=4)
        self.cmb_k = ttk.Combobox(ctrl, width=6, state="readonly", values=["auto", "2", "3", "4", "5"])
        self.cmb_k.current(3)
        self.cmb_k.grid(row=0, column=5, sticky=tk.W, padx=4, pady=4)

        ttk.Button(ctrl, text="Запустить k-means", command=self.run_rfm).grid(row=0, column=6, padx=6)
        ttk.Button(ctrl, text="Записать в БД", command=self._rfm_db).grid(row=0, column=7, padx=6)
        ttk.Button(ctrl, text="Экспорт .xlsx", command=self.export_rfm_excel).grid(row=0, column=8, padx=6)

        self.lbl_metrics = ttk.Label(
            self.tab_rfm,
            text="Метрики: запуска не было (Шкала: Z-score стандартизация)",
            font=("TkDefaultFont", 10, "bold"),
        )
        self.lbl_metrics.pack(fill=tk.X, padx=10, pady=(2, 4))

        cols = ("tier_id", "tier_name", "r", "f", "m", "disc", "cb", "promo")
        self.tree_tiers = ttk.Treeview(self.tab_rfm, columns=cols, show="headings", height=8)
        headers = {
            "tier_id": "ID",
            "tier_name": "Сегмент",
            "r": "Центроид R",
            "f": "Центроид F",
            "m": "Центроид M",
            "disc": "Скидка %",
            "cb": "Кэшбэк %",
            "promo": "Акция удержания",
        }
        for c in cols:
            self.tree_tiers.heading(c, text=headers[c])
            self.tree_tiers.column(c, width=110 if c != "promo" else 300, anchor=tk.W)
        self.tree_tiers.column("tier_id", width=45, anchor=tk.CENTER)
        self.tree_tiers.pack(fill=tk.X, padx=8, pady=(0, 6))

        client_cols = ("client_id", "company_name", "recency", "frequency", "monetary", "tier_name")
        self.tree_seg_clients = ttk.Treeview(
            self.tab_rfm, columns=client_cols, show="headings", height=9
        )
        c_headers = {
            "client_id": "ID",
            "company_name": "Покупатель",
            "recency": "R (дн.)",
            "frequency": "F (зак.)",
            "monetary": "M (руб.)",
            "tier_name": "Назначенный сегмент",
        }
        for c in client_cols:
            self.tree_seg_clients.heading(c, text=c_headers[c])
            self.tree_seg_clients.column(c, width=130 if c != "company_name" else 260, anchor=tk.W)
        self.tree_seg_clients.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

    def run_rfm(self) -> None:
        ref_date = self.ent_ref_date.get().strip()
        period_days = int(self.cmb_period.get())
        k_choice = self.cmb_k.get()

        rfm_df = extract_rfm_dataset(self.db_path, ref_date, period_days)
        clean_df, X_scaled, scaler = preprocess_rfm_features(rfm_df)

        if len(clean_df) < 2:
            messagebox.showwarning(
                "Недостаточно данных",
                "Для кластеризации нужно минимум 2 активных покупателя с оплаченными/отгруженными заказами.",
            )
            return

        if k_choice == "auto":
            max_k = min(7, len(clean_df) - 1)
            k_val, _ = evaluate_optimal_k(X_scaled, k_min=2, k_max=max(2, max_k))
        else:
            k_val = int(k_choice)
            if k_val >= len(clean_df):
                k_val = max(2, len(clean_df) - 1)

        segmented_df, tiers_df, quality_info = run_kmeans_segmentation(
            clean_df, X_scaled, scaler, n_clusters=k_val
        )

        self.last_segmented_df = segmented_df
        self.last_tiers_df = tiers_df
        self.last_quality_info = quality_info
        self.last_period_days = period_days

        self.lbl_metrics.config(
            text=(
                f"k={k_val} | WCSS={quality_info['wcss']} | "
                f"Silhouette={quality_info['silhouette']} | Итераций={quality_info['n_iter']}"
            )
        )

        for row in self.tree_tiers.get_children():
            self.tree_tiers.delete(row)
        for _, t in tiers_df.iterrows():
            self.tree_tiers.insert(
                "",
                tk.END,
                values=(
                    t["tier_id"],
                    t["tier_name"],
                    t["centroid_r"],
                    t["centroid_f"],
                    t["centroid_m"],
                    t["wholesale_disc"],
                    t["cashback_pct"],
                    t["promo_action"],
                ),
            )

        for row in self.tree_seg_clients.get_children():
            self.tree_seg_clients.delete(row)
        for _, c in segmented_df.iterrows():
            self.tree_seg_clients.insert(
                "",
                tk.END,
                values=(
                    c["client_id"],
                    c["company_name"],
                    c["recency"],
                    c["frequency"],
                    c["monetary"],
                    c["tier_name"],
                ),
            )

    def _ensure_results(self) -> bool:
        if self.last_segmented_df is None or self.last_tiers_df is None:
            messagebox.showwarning("Нет результатов", "Сначала нажмите «Запустить k-means».")
            return False
        return True

   def save_rfm_db(self) -> None:
        if not self._ensure_results():
            return
        report_path = str(self.base_dir / "RFM_Segmentation_Report.xlsx")
        save_results_to_db_and_excel(
            self.db_path,
            self.last_segmented_df,
            self.last_tiers_df,
            self.last_quality_info,
            self.last_period_days,
            report_path,
        )
        self.refresh_clients()
        self.refresh_bonuses()
        messagebox.showinfo(
            "Сохранено",
            f"Результаты записаны в таблицы BonusTiers, Clients и ClusteringLogs.\nОтчёт сохранён: {report_path}",
        )

    def export_rfm_excel(self) -> None:
        if not self._ensure_results():
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            initialfile="RFM_Segmentation_Report.xlsx",
            filetypes=[("Excel файлы", "*.xlsx")],
        )
        if not path:
            return
        with pd.ExcelWriter(path, engine="openpyxl") as writer:
            self.last_tiers_df.to_excel(writer, sheet_name="Сводка_сегментов", index=False)
            self.last_segmented_df.to_excel(writer, sheet_name="Реестр_покупателей", index=False)
            pd.DataFrame([self.last_quality_info]).to_excel(
                writer, sheet_name="Журнал_модели", index=False
            )
        messagebox.showinfo("Экспорт завершён", f"Отчёт сохранён в {path}")

    def _build_bonuses_tab(self) -> None:
        cols = ("tier_id", "tier_name", "r", "f", "m", "disc", "cb", "promo")
        self.tree_bonuses = ttk.Treeview(self.tab_bonuses, columns=cols, show="headings", height=12)
        headers = {
            "tier_id": "ID",
            "tier_name": "Сегмент",
            "r": "Центроид R",
            "f": "Центроид F",
            "m": "Центроид M",
            "disc": "Скидка %",
            "cb": "Кэшбэк %",
            "promo": "Рекомендуемая акция",
        }
        for c in cols:
            self.tree_bonuses.heading(c, text=headers[c])
            self.tree_bonuses.column(c, width=110 if c != "promo" else 320, anchor=tk.W)
        self.tree_bonuses.column("tier_id", width=45, anchor=tk.CENTER)
        self.tree_bonuses.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

    def refresh_bonuses(self) -> None:
        for row in self.tree_bonuses.get_children():
            self.tree_bonuses.delete(row)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT tier_id, tier_name, centroid_r, centroid_f, centroid_m,
                       wholesale_disc, cashback_pct, promo_action
                FROM BonusTiers
                ORDER BY tier_id
                """
            ).fetchall()
        for r in rows:
            self.tree_bonuses.insert("", tk.END, values=r)


if __name__ == "__main__":
    app = BookstoreApp()
    app.mainloop()
