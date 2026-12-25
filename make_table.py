import csv

def fmt(x: float) -> str:
    if abs(x) < 1e-9:
        return "0.0000"
    return f"{x:.4f}"

rows = []
with open("lab2_processed.csv", "r", encoding="utf-8") as f:
    reader = csv.DictReader(f)
    for i, r in enumerate(reader):
        if i >= 15:
            break
        rows.append((
            int(r["idx"]),
            fmt(float(r["raw"])),
            fmt(float(r["ema"])),
            fmt(float(r["fir"]))
        ))

# 1. Красивый CSV через точку с запятой (для Excel/Numbers)
with open("lab2_processed_pretty.csv", "w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f, delimiter=";")
    w.writerow(["idx", "raw", "ema", "fir"])
    w.writerows(rows)

# 2. Аккуратная HTML-таблица (для скриншота в Word)
html_rows = "\n".join(
    f"<tr><td>{i}</td><td>{raw}</td><td>{ema}</td><td>{fir}</td></tr>"
    for i, raw, ema, fir in rows
)

html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<title>Фрагмент lab2_processed.csv</title>
<style>
  body {{
    font-family: 'Segoe UI', Arial, sans-serif;
    background: #ffffff;
    margin: 30px;
    color: #111827;
  }}
  h2 {{
    font-size: 20px;
    margin-bottom: 6px;
  }}
  .sub {{
    font-size: 13px;
    color: #4b5563;
    margin-bottom: 16px;
  }}
  table {{
    border-collapse: collapse;
    width: 760px;
    font-size: 14px;
  }}
  th, td {{
    border: 1px solid #c4b5fd;
    padding: 8px 14px;
    text-align: right;
    font-family: 'Consolas', 'Courier New', monospace;
  }}
  th {{
    background: #ddd6fe;
    color: #2e1065;
    font-family: 'Segoe UI', Arial, sans-serif;
    font-weight: 700;
    text-align: center;
  }}
  tr:nth-child(even) td {{
    background: #faf5ff;
  }}
</style>
</head>
<body>
  <h2>Фрагмент экспорта результатов (lab2_processed.csv)</h2>
  <div class="sub">Показаны первые 15 отсчётов из 500. Индексы 1, 3, 5 … 999 соответствуют шагу дискретизации 2 (100 Гц → 50 Гц).</div>
  <table>
    <thead>
      <tr>
        <th>idx</th>
        <th>raw</th>
        <th>ema</th>
        <th>fir</th>
      </tr>
    </thead>
    <tbody>
{html_rows}
    </tbody>
  </table>
</body>
</html>
"""

with open("lab2_table.html", "w", encoding="utf-8") as f:
    f.write(html)

print("Готово: lab2_table.html и lab2_processed_pretty.csv")