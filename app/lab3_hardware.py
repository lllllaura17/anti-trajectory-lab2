import csv
import sqlite3
import threading
import time
import queue
from datetime import datetime

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from app.hw_sensor import HardwareSensorModel, discretize_and_quantize
from app.hw_buffer import DMARingBuffer

plt.rcParams["font.family"] = "DejaVu Sans"


def ema_filter(values, alpha=0.2):
    out = np.zeros(len(values), dtype=float)
    if len(values) == 0:
        return out
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = values[i] * alpha + out[i - 1] * (1.0 - alpha)
    return out


def fir_filter(values, coeffs=(0.1, 0.2, 0.4, 0.2, 0.1)):
    vals = np.asarray(values, dtype=float)
    out = np.zeros_like(vals)
    m = len(coeffs)
    for n in range(m - 1, len(vals)):
        acc = 0.0
        for j, b in enumerate(coeffs):
            acc += vals[n - j] * b
        out[n] = acc
    out[:m - 1] = vals[:m - 1]
    return out


def median_filter(values, k=5):
    vals = np.asarray(values, dtype=float)
    out = np.zeros_like(vals)
    half = k // 2
    for i in range(len(vals)):
        lo = max(0, i - half)
        hi = min(len(vals), i + half + 1)
        out[i] = np.median(vals[lo:hi])
    return out


def calc_snr_db(clean, noisy):
    clean = np.asarray(clean, dtype=float)
    noisy = np.asarray(noisy, dtype=float)
    noise = clean - noisy
    p_sig = np.sum(clean ** 2)
    p_noise = np.sum(noise ** 2) + 1e-12
    return 10.0 * np.log10(p_sig / p_noise)


def init_db():
    conn = sqlite3.connect("lab3_hardware.db")
    cur = conn.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS adc_blocks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        block_idx INTEGER,
        t_start REAL,
        mean_volts REAL,
        rms_volts REAL,
        queue_size INTEGER,
        dma_occupancy INTEGER,
        created_at TEXT
    );
    CREATE TABLE IF NOT EXISTS filtered_series (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sample_idx INTEGER,
        t_sec REAL,
        raw_quant REAL,
        ema REAL,
        fir REAL,
        median REAL
    );
    CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        action TEXT,
        entity TEXT,
        created_at TEXT
    );
    """)
    conn.commit()
    return conn, cur


def write_metrics_html(stats):
    rows = [
        ("Разрядность АЦП", "12 бит (4096 уровней)"),
        ("Опорное напряжение Vref", "4.096 В"),
        ("Напряжение смещения Vbias", "2.048 В"),
        ("Шаг квантования LSB", f"{stats['lsb_mv']:.3f} мВ"),
        ("Частота опроса датчика", "1000 Гц (dt = 0.001 с)"),
        ("Целевая частота выборки", "100 Гц (dt = 0.01 с)"),
        ("Коэффициент прореживания M", f"{stats['step']}"),
        ("Размер DMA-буфера", "64 отсчёта (6.4 блока по 10)"),
        ("СКО ошибки квантования", f"{stats['quant_rmse_mv']:.3f} мВ"),
        ("SNR аналогового сигнала (с шумом)", f"{stats['snr_analog']:.2f} дБ"),
        ("SNR после АЦП (12 бит)", f"{stats['snr_quant']:.2f} дБ"),
        ("SNR после фильтрации (Median+FIR)", f"{stats['snr_filt']:.2f} дБ"),
        ("Переполнения DMA (overrun)", f"{stats['overruns']} блока"),
        ("Потеряно отсчётов", f"{stats['lost_samples']} ({stats['loss_percent']:.2f} %)"),
        ("Пропускная способность конвейера", f"{stats['throughput_blocks_s']:.1f} блоков/с"),
        ("Среднее время обработки блока", f"{stats['avg_proc_us']:.1f} мкс"),
    ]
    tr = "\n".join(
        f"<tr><td style='text-align:left'>{k}</td><td>{v}</td></tr>"
        for k, v in rows
    )
    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<title>Метрики аппаратного конвейера ЛР3</title>
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; background:#fff; margin:28px; color:#111827; }}
  h2 {{ font-size:20px; color:#2e1065; margin-bottom:4px; }}
  .sub {{ font-size:13px; color:#4b5563; margin-bottom:14px; }}
  table {{ border-collapse:collapse; width:760px; font-size:14px; }}
  th {{ background:#ddd6fe; color:#2e1065; border:1px solid #c4b5fd; padding:8px 12px; }}
  td {{ border:1px solid #c4b5fd; padding:7px 12px; font-family:'Consolas','Courier New',monospace; }}
  tr:nth-child(even) td {{ background:#faf5ff; }}
</style>
</head>
<body>
  <h2>Метрики модели аппаратного датчика и АЦП (ЛР №3)</h2>
  <div class="sub">Платформа «Анти-траектория», вариант 1: A=[1.0, 0.5, 0.25], F=[0.1, 0.1, 0.4] Гц</div>
  <table>
    <thead><tr><th>Параметр / метрика</th><th>Значение</th></tr></thead>
    <tbody>
      {tr}
    </tbody>
  </table>
</body>
</html>"""
    with open("lab3_metrics_table.html", "w", encoding="utf-8") as f:
        f.write(html)


def main():
    duration = 10.0
    dt = 0.001          # 1000 Гц
    target_dt = 0.01    # 100 Гц
    block_size = 10     # 10 отсчётов = 1 блок на 100 Гц

    sensor = HardwareSensorModel(
        amplitudes=[1.0, 0.5, 0.25],
        frequencies=[0.1, 0.1, 0.4],
        noise_level=0.04,
        drift_rate=0.008,
        hf_freq=15.0,
        hf_amp=0.08,
    )

    # 1. Аналоговый сигнал с датчика (1000 Гц)
    t_raw, analog, clean, disturbance = sensor.read_signal(duration=duration, dt=dt, seed=42)

    # 2. Дискретизация 1000 -> 100 Гц + АЦП 12 бит
    t_disc, discrete, codes, quantized, lsb, sat_count, step = discretize_and_quantize(
        analog, original_dt=dt, target_dt=target_dt, bits=12, vref=4.096, v_bias=2.048
    )

    # 3. Эталон для оценки SNR на частоте 100 Гц (без помех и шума)
    clean_disc = sensor.clean_signal(t_disc)
    quant_error = quantized - clean_disc

    # 4. Многопоточный конвейер: producer -> Queue + DMA -> consumer
    dma = DMARingBuffer(maxlen=64)
    q = queue.Queue(maxsize=32)
    stop_flag = threading.Event()
    occupancy_log = []
    queue_log = []
    overrun_blocks = []
    block_records = []
    processing_times_us = []

    def producer():
        n_blocks = len(quantized) // block_size
        for b_idx in range(n_blocks):
            block = quantized[b_idx * block_size:(b_idx + 1) * block_size]
            occ, overflow = dma.push_block(block)
            try:
                q.put((b_idx, block), timeout=0.01)
            except queue.Full:
                # backpressure: сбрасываем один старый блок из очереди
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                q.put((b_idx, block))
            occupancy_log.append(occ)
            queue_log.append(q.qsize())
            if overflow > 0:
                overrun_blocks.append(b_idx)
            time.sleep(0.0003)
        q.put(None)

    def consumer():
        while True:
            item = q.get()
            if item is None:
                break
            b_idx, block = item
            t0 = time.perf_counter()
            # имитация кратковременной задержки ОС/GC на 120-м блоке -> переполнение DMA
            if b_idx == 120:
                time.sleep(0.004)
            # читаем из DMA
            _ = dma.pop_block(block_size)
            # запись агрегата блока в БД
            block_records.append((
                b_idx,
                b_idx * target_dt,
                float(np.mean(block)),
                float(np.sqrt(np.mean(block ** 2))),
                q.qsize(),
                dma.occupancy(),
                datetime.now().isoformat()
            ))
            dt_us = (time.perf_counter() - t0) * 1e6
            processing_times_us.append(dt_us)

    prod = threading.Thread(target=producer, name="adc_reader", daemon=True)
    cons = threading.Thread(target=consumer, name="processing_worker", daemon=True)
    prod.start()
    cons.start()
    prod.join()
    cons.join()

    # 5. Фильтрация (проводим по квантованному сигналу 100 Гц)
    ema_sig = ema_filter(quantized, alpha=0.2)
    fir_sig = fir_filter(quantized, coeffs=(0.1, 0.2, 0.4, 0.2, 0.1))
    med_sig = median_filter(quantized, k=5)
    # Каскад: медиана -> FIR (сглаживание ВЧ и выбросов)
    cascade_sig = fir_filter(med_sig, coeffs=(0.1, 0.2, 0.4, 0.2, 0.1))

    # 6. Метрики качества
    snr_analog = calc_snr_db(clean_disc, discrete)
    snr_quant = calc_snr_db(clean_disc, quantized)
    snr_filt = calc_snr_db(clean_disc, cascade_sig)
    quant_rmse_mv = float(np.sqrt(np.mean(quant_error ** 2)) * 1000.0)
    lsb_mv = lsb * 1000.0

    stats = {
        "lsb_mv": lsb_mv,
        "step": step,
        "quant_rmse_mv": quant_rmse_mv,
        "snr_analog": snr_analog,
        "snr_quant": snr_quant,
        "snr_filt": snr_filt,
        "overruns": dma.stats()["overruns"],
        "lost_samples": dma.stats()["lost_samples"],
        "loss_percent": dma.stats()["loss_percent"],
        "throughput_blocks_s": len(quantized) / duration / block_size * 10.0,  # 100 Гц блоков/с
        "avg_proc_us": float(np.mean(processing_times_us)) if processing_times_us else 0.0,
    }

    # 7. Запись в SQLite
    conn, cur = init_db()
    cur.execute("DELETE FROM adc_blocks")
    cur.execute("DELETE FROM filtered_series")
    cur.execute("DELETE FROM audit_log")
    cur.executemany(
        "INSERT INTO adc_blocks(block_idx,t_start,mean_volts,rms_volts,queue_size,dma_occupancy,created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        block_records
    )
    for i in range(len(t_disc)):
        cur.execute(
            "INSERT INTO filtered_series(sample_idx,t_sec,raw_quant,ema,fir,median) VALUES (?,?,?,?,?,?)",
            (i, float(t_disc[i]), float(quantized[i]), float(ema_sig[i]),
             float(fir_sig[i]), float(med_sig[i]))
        )
    cur.execute(
        "INSERT INTO audit_log(action, entity, created_at) VALUES (?,?,?)",
        ("run_hardware_pipeline", "lab3_hardware", datetime.now().isoformat())
    )
    conn.commit()
    conn.close()

    # 8. CSV с метриками
    with open("lab3_hardware_eval.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["metric", "value"])
        for k, v in stats.items():
            w.writerow([k, f"{v:.4f}" if isinstance(v, float) else v])

    # 9. HTML-таблица для скриншота
    write_metrics_html(stats)

    # ================= ГРАФИКИ =================

    # Рисунок 4: аналоговый сигнал с помехами и шумом
    plt.figure(figsize=(11, 4.5))
    plt.plot(t_raw, clean, "--", color="#9ca3af", linewidth=1.2, label="Идеальный полезный сигнал")
    plt.plot(t_raw, analog, color="#2563eb", linewidth=0.6, alpha=0.85, label="Аналоговый сигнал датчика (шум + ВЧ-помеха + дрейф)")
    plt.title("Модель аппаратного датчика: аналоговый сигнал до АЦП (1000 Гц)")
    plt.xlabel("Время, с")
    plt.ylabel("Напряжение, В")
    plt.grid(True, alpha=0.4)
    plt.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig("fig4_analog_noisy.png", dpi=180)
    plt.close()

    # Рисунок 5: квантование АЦП (ступеньки) + ошибка квантования
    zoom = 60
    fig, axs = plt.subplots(2, 1, figsize=(11, 6.2), gridspec_kw={"height_ratios": [2, 1]})
    axs[0].plot(t_disc[:zoom], discrete[:zoom], color="#2563eb", linewidth=1.6, label="Вход АЦП (100 Гц)")
    axs[0].step(t_disc[:zoom], quantized[:zoom], where="mid", color="#dc2626", linewidth=1.4, label="Выход 12-бит АЦП (ступеньки)")
    axs[0].set_title("Квантование 12-битным АЦП (Vref=4.096 В, LSB=1 мВ), фрагмент 0…0.6 с")
    axs[0].set_ylabel("Напряжение, В")
    axs[0].grid(True, alpha=0.4)
    axs[0].legend(fontsize=8)
    axs[1].plot(t_disc[:zoom], quant_error[:zoom] * 1000.0, color="#059669", linewidth=1.2)
    axs[1].axhline(0.5, color="#dc2626", linestyle="--", linewidth=1, label="+0.5 LSB")
    axs[1].axhline(-0.5, color="#dc2626", linestyle="--", linewidth=1, label="-0.5 LSB")
    axs[1].set_title("Ошибка квантования (мВ)")
    axs[1].set_xlabel("Время, с")
    axs[1].set_ylabel("Ошибка, мВ")
    axs[1].grid(True, alpha=0.4)
    axs[1].legend(fontsize=8)
    plt.tight_layout()
    plt.savefig("fig5_adc_quantization.png", dpi=180)
    plt.close()

    # Рисунок 6: дискретизация 1000 -> 100 Гц
    max_show = 500  # 0..0.5 с
    plt.figure(figsize=(11, 4.5))
    plt.plot(t_raw[:max_show], analog[:max_show], color="#94a3b8", linewidth=0.9, label="Поток с датчика 1000 Гц")
    plt.plot(t_disc[:50], discrete[:50], "ro-", markersize=5, linewidth=1.2, label="Выборка 100 Гц (M=10)")
    plt.title("Дискретизация / синхронизация выборки: 1000 Гц → 100 Гц (фрагмент 0…0.5 с)")
    plt.xlabel("Время, с")
    plt.ylabel("Напряжение, В")
    plt.grid(True, alpha=0.4)
    plt.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig("fig6_discretization.png", dpi=180)
    plt.close()

    # Рисунок 7: DMA-буфер, очередь и переполнения
    fig, axs = plt.subplots(2, 1, figsize=(11, 6.0), gridspec_kw={"height_ratios": [2, 1]})
    blocks_x = list(range(len(occupancy_log)))
    axs[0].plot(blocks_x, occupancy_log, color="#7c3aed", linewidth=1.4, label="Заполненность DMA-буфера (отсчёты)")
    axs[0].axhline(64, color="#dc2626", linestyle="--", label="maxlen = 64")
    for ob in overrun_blocks:
        axs[0].axvline(ob, color="#ef4444", alpha=0.35, linewidth=2)
    axs[0].set_title("Кольцевой DMA-буфер и очередь: контроль переполнения (overrun)")
    axs[0].set_ylabel("Занято, отсчётов")
    axs[0].grid(True, alpha=0.4)
    axs[0].legend(fontsize=8)
    axs[1].plot(blocks_x, queue_log, color="#0ea5e9", linewidth=1.2, label="Размер очереди Queue (maxsize=32)")
    axs[1].axhline(32, color="#f59e0b", linestyle="--", label="maxsize = 32")
    axs[1].set_xlabel("Номер блока (100 Гц)")
    axs[1].set_ylabel("Очередь, блоков")
    axs[1].grid(True, alpha=0.4)
    axs[1].legend(fontsize=8)
    plt.tight_layout()
    plt.savefig("fig7_dma_buffer.png", dpi=180)
    plt.close()

    # Рисунок 8: сравнение фильтров на фрагменте 0..2 с
    n_show = 200
    plt.figure(figsize=(11, 4.8))
    plt.plot(t_disc[:n_show], quantized[:n_show], color="#94a3b8", linewidth=1.0, alpha=0.8, label="Квантованный сигнал (12 бит)")
    plt.plot(t_disc[:n_show], ema_sig[:n_show], color="#2563eb", linewidth=1.5, label="EMA (α=0.2)")
    plt.plot(t_disc[:n_show], fir_sig[:n_show], color="#f59e0b", linewidth=1.5, label="FIR (B=[0.1,0.2,0.4,0.2,0.1])")
    plt.plot(t_disc[:n_show], med_sig[:n_show], color="#10b981", linewidth=1.5, label="Медианный фильтр (k=5)")
    plt.title("Предварительная обработка сигнала: сравнение EMA, FIR и медианного фильтра (0…2 с)")
    plt.xlabel("Время, с")
    plt.ylabel("Напряжение, В")
    plt.grid(True, alpha=0.4)
    plt.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig("fig8_filters_compare.png", dpi=180)
    plt.close()

    # Рисунок 9: спектр (FFT) и SNR
    fs_disc = 100.0
    n_fft = len(quantized)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / fs_disc)
    spec_before = np.abs(np.fft.rfft(quantized)) / n_fft * 2.0
    spec_after = np.abs(np.fft.rfft(cascade_sig)) / n_fft * 2.0

    plt.figure(figsize=(11, 4.6))
    plt.plot(freqs, spec_before, color="#94a3b8", linewidth=1.2, label=f"До фильтрации (SNR={snr_quant:.2f} дБ)")
    plt.plot(freqs, spec_after, color="#dc2626", linewidth=1.6, label=f"После Median+FIR (SNR={snr_filt:.2f} дБ)")
    plt.xlim(0, 30)
    plt.title("Спектр сигнала (FFT): подавление ВЧ-помехи 15 Гц и шума")
    plt.xlabel("Частота, Гц")
    plt.ylabel("Амплитуда, В")
    plt.grid(True, alpha=0.4)
    plt.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig("fig9_fft_snr.png", dpi=180)
    plt.close()

    # Рисунок 10: хронометраж обработки блока (мкс) и интеграция с AdaptiveEngine
    plt.figure(figsize=(10, 4.2))
    plt.plot(range(len(processing_times_us)), processing_times_us, color="#7c3aed", linewidth=1.0)
    plt.axhline(float(np.mean(processing_times_us)), color="#dc2626", linestyle="--",
                label=f"Среднее: {np.mean(processing_times_us):.1f} мкс (бюджет 100 Гц = 10 000 мкс)")
    plt.title("Хронометраж обработки одного блока (10 отсчётов) в потоке processing_worker")
    plt.xlabel("Номер блока")
    plt.ylabel("Время обработки, мкс")
    plt.grid(True, alpha=0.4)
    plt.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig("fig10_pipeline_latency.png", dpi=180)
    plt.close()

    print("=== Лабораторная работа №3: аппаратная модель и АЦП ===")
    print(f"Частота датчика: 1000 Гц -> целевая: 100 Гц (M={step})")
    print(f"АЦП: 12 бит, Vref=4.096 В, Vbias=2.048 В, LSB={lsb_mv:.3f} мВ, насыщений: {sat_count}")
    print(f"СКО ошибки квантования: {quant_rmse_mv:.3f} мВ")
    print(f"SNR аналог: {snr_analog:.2f} дБ | после АЦП: {snr_quant:.2f} дБ | после фильтра: {snr_filt:.2f} дБ")
    print(f"DMA-буфер: maxlen=64, переполнений={stats['overruns']}, потеряно={stats['lost_samples']} ({stats['loss_percent']:.2f}%)")
    print(f"Среднее время обработки блока: {stats['avg_proc_us']:.1f} мкс")
    print("Сохранено: lab3_hardware.db, lab3_hardware_eval.csv, lab3_metrics_table.html, fig4..fig10 PNG")


if __name__ == "__main__":
    main()