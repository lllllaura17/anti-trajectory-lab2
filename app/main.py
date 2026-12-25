import csv
import math
import sqlite3
from collections import deque

import matplotlib
matplotlib.use("Agg")  # сохраняет графики без открытия окон
import matplotlib.pyplot as plt

from app.buffer import RingBuffer
from app.preprocessor import Preprocessor
from app.sampler import Sampler
from app.source import TelemetrySource

plt.rcParams["font.family"] = "DejaVu Sans"


def init_db():
    conn = sqlite3.connect("lab2_signals.db")
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idx INTEGER,
            raw REAL,
            ema REAL,
            fir REAL
        )
    """)
    conn.commit()
    return conn, cur


def make_plots(src, sampler, sampled_idx, sampled_vals, ema_all, fir_all):
    # 1. Входной сигнал и гармоники
    A, F = src.amplitudes, src.frequencies
    xs = list(range(200))
    h1 = [A[0] * math.sin(2 * math.pi * F[0] * i) for i in xs]
    h2 = [A[1] * math.sin(2 * math.pi * F[1] * i) for i in xs]
    h3 = [A[2] * math.sin(2 * math.pi * F[2] * i) for i in xs]
    total = [h1[k] + h2[k] + h3[k] for k in range(len(xs))]

    plt.figure(figsize=(11, 4.5))
    plt.plot(xs, h1, alpha=0.6, label=f"Гармоника 1 (A={A[0]}, F={F[0]})")
    plt.plot(xs, h2, alpha=0.6, label=f"Гармоника 2 (A={A[1]}, F={F[1]})")
    plt.plot(xs, h3, alpha=0.6, label=f"Гармоника 3 (A={A[2]}, F={F[2]})")
    plt.plot(xs, total, "k-", linewidth=1.8, label="Суммарный сигнал X(i)")
    plt.title("Аддитивная модель входного сигнала (вариант 1)")
    plt.xlabel("Номер отсчёта i")
    plt.ylabel("Амплитуда")
    plt.grid(True)
    plt.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig("fig3_input_signal.png", dpi=180)
    plt.close()

    # 2. Заполнение кольцевого буфера
    buf_demo = deque(maxlen=16)
    sizes = []
    for v in sampled_vals[:150]:
        buf_demo.append(v)
        sizes.append(len(buf_demo))

    plt.figure(figsize=(11, 3.8))
    plt.plot(range(1, len(sizes) + 1), sizes, "b-", linewidth=2)
    plt.axhline(16, color="r", linestyle="--", label="maxlen = 16")
    plt.title("Заполнение кольцевого буфера RingBuffer (deque(maxlen=16))")
    plt.xlabel("Число поступивших отсчётов")
    plt.ylabel("Текущий размер буфера")
    plt.grid(True)
    plt.legend()
    plt.tight_layout()
    plt.savefig("fig4_ring_buffer.png", dpi=180)
    plt.close()

    # 3. Дискретизация 100 Гц -> 50 Гц (увеличенный фрагмент 0..0.4 с)
    max_show = 40
    t_src = [i / sampler.source_fs for i in range(max_show)]
    x_full = [src.generate(i) for i in range(max_show)]
    idx_show = [idx for idx in sampled_idx if idx < max_show]
    t_smp = [i / sampler.source_fs for i in idx_show]
    x_smp = [sampled_vals[sampled_idx.index(i)] for i in idx_show]

    plt.figure(figsize=(11, 4.5))
    plt.plot(t_src, x_full, "-", linewidth=1.4, alpha=0.6, label="Исходный поток 100 Гц")
    plt.plot(t_smp, x_smp, "ro", markersize=7, label="Выборка 50 Гц (step=2)")
    plt.title("Дискретизация / синхронизация выборки: 100 Гц → 50 Гц (фрагмент 0…0,4 с)")
    plt.xlabel("Время, с")
    plt.ylabel("Амплитуда")
    plt.grid(True)
    plt.legend()
    plt.tight_layout()
    plt.savefig("fig5_discretization.png", dpi=180)
    plt.close()

    # 4. Полный график Raw vs EMA vs FIR
    plt.figure(figsize=(11, 4.5))
    plt.plot(sampled_vals, label="Raw (после дискретизации)", alpha=0.35)
    plt.plot(ema_all, label="EMA (alpha=0.182)", linewidth=1.4)
    plt.plot(fir_all, label="FIR (B=[0.1, 0.2, 0.4, 0.2, 0.1])", linewidth=1.4)
    plt.title("Предварительная обработка: Raw vs EMA vs FIR (500 отсчётов)")
    plt.xlabel("Номер отсчёта после дискретизации")
    plt.ylabel("Амплитуда")
    plt.grid(True)
    plt.legend()
    plt.tight_layout()
    plt.savefig("fig6_ema_fir_full.png", dpi=180)
    plt.close()

    # 5. Увеличенный фрагмент 0..120
    n_zoom = 120
    plt.figure(figsize=(11, 4.5))
    plt.plot(range(n_zoom), sampled_vals[:n_zoom], "o-", markersize=3, alpha=0.5, label="Raw")
    plt.plot(range(n_zoom), ema_all[:n_zoom], "r-", linewidth=2, label="EMA")
    plt.plot(range(n_zoom), fir_all[:n_zoom], "g-", linewidth=2, label="FIR (B=[0.1, 0.2, 0.4, 0.2, 0.1])")
    plt.title("Увеличенный фрагмент 0…120: сглаживание высокочастотной составляющей")
    plt.xlabel("Номер отсчёта после дискретизации")
    plt.ylabel("Амплитуда")
    plt.grid(True)
    plt.legend()
    plt.tight_layout()
    plt.savefig("fig7_ema_fir_zoom.png", dpi=180)
    plt.close()


def main():
    src = TelemetrySource()
    buf = RingBuffer(maxlen=16)
    sampler = Sampler(source_frequency_hz=100.0, target_frequency_hz=50.0)
    prep = Preprocessor(n_ema=10)

    conn, cur = init_db()
    rows = []
    sampled_idx, sampled_vals, ema_all, fir_all = [], [], [], []

    for i in range(1000):
        x = src.generate(i)
        sampled = sampler.accept(x)
        if sampled is None:
            continue

        buf.push(sampled)
        ema_val = prep.ema(sampled)
        fir_val = prep.fir(buf.history())

        sampled_idx.append(i)
        sampled_vals.append(sampled)
        ema_all.append(ema_val)
        fir_all.append(fir_val)

        rows.append((i, sampled, ema_val, fir_val))
        cur.execute(
            "INSERT INTO samples(idx, raw, ema, fir) VALUES (?, ?, ?, ?)",
            (i, sampled, ema_val, fir_val)
        )

    conn.commit()
    conn.close()

    with open("lab2_processed.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["idx", "raw", "ema", "fir"])
        w.writerows(rows)

    make_plots(src, sampler, sampled_idx, sampled_vals, ema_all, fir_all)

    print(f"Частота источника: {sampler.source_fs} Гц")
    print(f"Целевая частота: {sampler.target_fs} Гц")
    print(f"Шаг дискретизации: {sampler.step}")
    print(f"Фактическая частота выборки: {sampler.actual_frequency_hz} Гц")
    print(f"Обработано отсчётов: {len(rows)}")
    print("Сохранено: lab2_signals.db, lab2_processed.csv, fig3..fig7 PNG")


if __name__ == "__main__":
    main()