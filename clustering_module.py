import sqlite3
from datetime import datetime
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score, davies_bouldin_score, calinski_harabasz_score


def extract_rfm_dataset(db_path: str, ref_date: str, period_days: int = 365) -> pd.DataFrame:
    """Извлечение и консолидация RFM-показателей из таблиц Clients и Orders."""
    query = """
        SELECT
            c.client_id,
            c.company_name,
            CAST(julianday(?) - julianday(MAX(o.order_date)) AS INTEGER) AS recency,
            COUNT(o.order_id) AS frequency,
            ROUND(SUM(o.total_amount), 2) AS monetary
        FROM Clients c
        INNER JOIN Orders o ON c.client_id = o.client_id
        WHERE o.status IN ('paid', 'shipped')
          AND o.order_date >= date(?, '-' || ? || ' days')
          AND o.order_date <= date(?)
        GROUP BY c.client_id, c.company_name
        ORDER BY c.client_id;
    """
    with sqlite3.connect(db_path) as conn:
        rfm_df = pd.read_sql_query(query, conn, params=(ref_date, ref_date, period_days, ref_date))
    return rfm_df


def preprocess_rfm_features(rfm_df: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray, StandardScaler]:
    """Очистка данных от пропусков/аномалий и Z-score стандартизация признаков R, F, M."""
    clean_df = rfm_df.dropna(subset=['recency', 'frequency', 'monetary']).copy()
    clean_df = clean_df[
        (clean_df['recency'] >= 0) &
        (clean_df['frequency'] > 0) &
        (clean_df['monetary'] > 0)
    ].reset_index(drop=True)
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(clean_df[['recency', 'frequency', 'monetary']].values)
    return clean_df, X_scaled, scaler


def evaluate_optimal_k(
    X_scaled: np.ndarray, k_min: int = 2, k_max: int = 7, random_state: int = 42
) -> tuple[int, pd.DataFrame]:
    """Оценка качества кластеризации для диапазона k (метод локтя и коэффициент силуэта)."""
    records = []
    for k in range(k_min, k_max + 1):
        model = KMeans(n_clusters=k, init='k-means++', n_init=10, max_iter=300, tol=1e-4, random_state=random_state)
        labels = model.fit_predict(X_scaled)
        records.append({
            'k': k,
            'wcss': round(float(model.inertia_), 4),
            'silhouette': round(float(silhouette_score(X_scaled, labels)), 4),
            'davies_bouldin': round(float(davies_bouldin_score(X_scaled, labels)), 4),
            'calinski_harabasz': round(float(calinski_harabasz_score(X_scaled, labels)), 2),
        })
    metrics_df = pd.DataFrame(records)
    best_k = int(metrics_df.loc[metrics_df['silhouette'].idxmax(), 'k'])
    return best_k, metrics_df


def run_kmeans_segmentation(
    clean_df: pd.DataFrame,
    X_scaled: np.ndarray,
    scaler: StandardScaler,
    n_clusters: int = 4,
    random_state: int = 42
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Обучение k-means++, обратное нормирование центроидов и назначение бонусных правил."""
    model = KMeans(n_clusters=n_clusters, init='k-means++', n_init=10, max_iter=300, tol=1e-4, random_state=random_state)
    raw_labels = model.fit_predict(X_scaled)

    centroids_orig = scaler.inverse_transform(model.cluster_centers_)
    cent_df = pd.DataFrame(centroids_orig, columns=['centroid_r', 'centroid_f', 'centroid_m'])
    cent_df['raw_id'] = range(n_clusters)
    cent_df = cent_df.sort_values(by=['centroid_m', 'centroid_r'], ascending=[False, True]).reset_index(drop=True)
    cent_df['tier_id'] = cent_df.index

    label_map = dict(zip(cent_df['raw_id'], cent_df['tier_id']))
    segmented_df = clean_df.copy()
    segmented_df['tier_id'] = pd.Series(raw_labels).map(label_map)

    loyalty_rules = [
        ("VIP-партнеры", 15.0, 7.0, "Отсрочка платежа 30 дней, персональный менеджер"),
        ("Лояльные постоянные", 10.0, 5.0, "Бесплатная доставка от 50 000 руб., накопительный кэшбэк"),
        ("Новички и разовые", 5.0, 3.0, "Приветственный бонус на 2-й и 3-й заказы"),
        ("Зона риска (отток)", 5.0, 10.0, "Повышенный реактивационный кэшбэк 10% на 30 дней"),
    ]

    tiers_rows = []
    for idx, row in cent_df.iterrows():
        name, disc, cb, promo = loyalty_rules[idx] if idx < len(loyalty_rules) else (f"Сегмент {idx}", 5.0, 2.0, "Базовые условия")
        tiers_rows.append({
            'tier_id': int(idx),
            'tier_name': name,
            'centroid_r': round(float(row['centroid_r']), 2),
            'centroid_f': round(float(row['centroid_f']), 2),
            'centroid_m': round(float(row['centroid_m']), 2),
            'wholesale_disc': disc,
            'cashback_pct': cb,
            'promo_action': promo
        })

    tiers_df = pd.DataFrame(tiers_rows)
    segmented_df = segmented_df.merge(tiers_df[['tier_id', 'tier_name', 'wholesale_disc', 'cashback_pct']], on='tier_id', how='left')

    quality_info = {
        'wcss': round(float(model.inertia_), 4),
        'silhouette': round(float(silhouette_score(X_scaled, raw_labels)), 4),
        'n_iter': int(model.n_iter_)
    }
    return segmented_df, tiers_df, quality_info


def save_results_to_db_and_excel(
    db_path: str,
    segmented_df: pd.DataFrame,
    tiers_df: pd.DataFrame,
    quality_info: dict,
    period_days: int,
    excel_path: str
) -> None:
    """Сохранение результатов кластеризации в таблицы БД SQLite и в отчет Excel (.xlsx)."""
    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys = ON;")
        cur.execute("UPDATE Clients SET tier_id = NULL;")
        cur.execute("DELETE FROM BonusTiers;")

        for _, t in tiers_df.iterrows():
            cur.execute(
                """INSERT INTO BonusTiers
                   (tier_id, tier_name, centroid_r, centroid_f, centroid_m, wholesale_disc, cashback_pct, promo_action)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (t['tier_id'], t['tier_name'], t['centroid_r'], t['centroid_f'],
                 t['centroid_m'], t['wholesale_disc'], t['cashback_pct'], t['promo_action'])
            )

        for _, c in segmented_df.iterrows():
            cur.execute(
                """UPDATE Clients
                   SET tier_id = ?, last_recency = ?, last_frequency = ?, last_monetary = ?
                   WHERE client_id = ?""",
                (int(c['tier_id']), int(c['recency']), int(c['frequency']), float(c['monetary']), int(c['client_id']))
            )

        cur.execute(
            """INSERT INTO ClusteringLogs (run_date, period_days, n_clusters, wcss_inertia, silhouette_score)
               VALUES (?, ?, ?, ?, ?)""",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), period_days, len(tiers_df),
             quality_info['wcss'], quality_info['silhouette'])
        )
        conn.commit()

    with pd.ExcelWriter(excel_path, engine='openpyxl') as writer:
        tiers_df.to_excel(writer, sheet_name='Сводка_сегментов', index=False)
        segmented_df.to_excel(writer, sheet_name='Реестр_покупателей', index=False)
        pd.DataFrame([quality_info]).to_excel(writer, sheet_name='Журнал_модели', index=False)
