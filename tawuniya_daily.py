#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
تقرير يومي — طلبات التعاونية (قطع غيار)
========================================
بيقرا تبويب «الطلبات» وتبويب «ملخص» من شيت المتابعة،
ويطلع تقرير صفحة واحدة بالعربي (HTML + PDF).

التشغيل:
    python tawuniya_daily.py                 # النهاردة
    python tawuniya_daily.py --date 2026-12-29
    python tawuniya_daily.py --dir data      # مجلد فيه الطلبات.csv و ملخص.csv

مفيش أي مكتبة خارجية. بيشتغل بـ Python 3.8+ بس.
"""

import argparse
import csv
import datetime
import io
import os
import shutil
import subprocess
import sys
import unicodedata
import urllib.request

# ============================================================
# 1) الإعدادات — كل اللي بيتغير لو حولته لتقرير تاني
# ============================================================
CONFIG = {
    # رقم الشيت (من اللينك بين /d/ و /edit)
    "sheet_id": "1tw4KlhgKZGJL-BFd9qZv9BLPQJulTbiDaJfGlSuiWk0",

    # أسماء التبويبات وأسماء ملفات CSV اللي بيتصدّر منها
    "tab_requests": "الطلبات",
    "tab_summary": "ملخص",
    "file_requests": "الطلبات.csv",
    "file_summary": "ملخص.csv",

    # لو حبيت يقرا من لينك CSV مباشرة بدل الملفات، حط اللينك هنا
    "url_requests": "",
    "url_summary": "",

    # لو الخانة اللي فيها اليوم والشهر من غير سنة (زي 21-12)
    "default_year": 2026,

    # كام يوم يطلعوا في جدول الأيام اللي فاتت
    "table_days": 5,

    # اسم ملفات الخروج
    "out_prefix": "tawuniya-report",
}

# ============================================================
# 2) أدوات صغيرة
# ============================================================
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
WEEKDAYS_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


def digits(text):
    """يحوّل الأرقام العربي لاتيني."""
    return str(text).translate(AR_DIGITS)


def clean(text):
    """يشيل المسافات الزيادة."""
    return digits(text or "").strip()


def number(text, default=None):
    """يحوّل خانة لرقم. بيرجع default لو الخانة فاضية أو مش رقم."""
    s = clean(text).replace(",", "").replace("٬", "")
    if s in ("", "-", "—", "غير معروف"):
        return default
    if s.endswith("%"):
        s = s[:-1].strip()
        try:
            return float(s) / 100.0
        except ValueError:
            return default
    try:
        v = float(s)
        return int(v) if v == int(v) else v
    except ValueError:
        return default


def parse_date(value, default_year):
    """يحوّل التاريخ اللي في الشيت لتاريخ حقيقي.
    بيقبل: 30-12-2026 و 21-12 و 2026-12-30 و 30/12/2026."""
    s = clean(value).replace("/", "-").replace(".", "-").replace(" ", "")
    if not s:
        return None
    parts = [p for p in s.split("-") if p]
    try:
        if len(parts) == 3:
            a, b, c = parts
            if len(a) == 4:                      # 2026-12-30
                y, m, d = int(a), int(b), int(c)
            else:                                # 30-12-2026
                d, m, y = int(a), int(b), int(c)
            return datetime.date(y, m, d)
        if len(parts) == 2:                      # 21-12
            return datetime.date(default_year, int(parts[1]), int(parts[0]))
    except ValueError:
        return None
    return None


def ar_date(day):
    """30 ديسمبر 2026 — الأربعاء"""
    return "%d %s %d" % (day.day, MONTHS_AR[day.month - 1], day.year)


def ar_day_name(day):
    return WEEKDAYS_AR[day.weekday()]


def esc(text):
    """تهريب النص قبل ما يدخل HTML."""
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def norm(text):
    """تطبيع نص عربي للمقارنة (يشيل التشكيل والمسافات)."""
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.replace("ـ", "").strip()


# ============================================================
# 3) قراءة البيانات
# ============================================================
class DataError(Exception):
    pass


def read_csv_text(path, label):
    """يقرا CSV من ملف أو من لينك."""
    if path.startswith("http://") or path.startswith("https://"):
        try:
            req = urllib.request.Request(path, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
        except Exception as e:
            raise DataError("مش قادر أحمّل %s من اللينك: %s" % (label, e))
    else:
        if not os.path.exists(path):
            raise DataError("مفيش ملف اسمه %s" % path)
        with open(path, "rb") as f:
            raw = f.read()
    return raw.decode("utf-8-sig", errors="replace")


def resolve_path(folder, wanted, tab):
    """يدور على الملف بالاسم بالظبط، ولو مش موجود ياخد أي CSV اسمه فيه اسم التبويب."""
    exact = os.path.join(folder, wanted)
    if os.path.exists(exact):
        return exact
    try:
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith(".csv") and norm(tab) in norm(name):
                return os.path.join(folder, name)
    except OSError:
        pass
    return exact


def read_table(path, label):
    """بيرجع صفوف CSV كقوائم نص."""
    text = read_csv_text(path, label)
    rows = []
    for row in csv.reader(io.StringIO(text)):
        cells = [clean(c) for c in row]
        if any(cells):
            rows.append(cells)
    if not rows:
        raise DataError("الملف %s فاضي" % label)
    return rows


def find_column(header, words, fallback):
    """يدور على العمود بالاسم، ولو ملقاهوش ياخد رقم ثابت."""
    for i, cell in enumerate(header):
        n = norm(cell)
        for w in words:
            if norm(w) in n:
                return i
    return fallback


def parse_requests(rows):
    """تبويب الطلبات → قايمة طلبات مسجّلة."""
    head_at = 0
    for i, row in enumerate(rows[:10]):
        if any("المطالبة" in norm(c) for c in row):
            head_at = i
            break
    header = rows[head_at]
    col = {
        "date":   find_column(header, ["التاريخ"], 0),
        "claim":  find_column(header, ["المطالبة"], 2),
        "brand":  find_column(header, ["الماركة"], 5),
        "city":   find_column(header, ["المدينة"], 8),
        "parts":  find_column(header, ["عدد القطع", "القطع"], 9),
        "status": find_column(header, ["الحالة"], 10),
    }

    def cell(row, key):
        i = col[key]
        return row[i] if i < len(row) else ""

    out = []
    for row in rows[head_at + 1:]:
        day = parse_date(cell(row, "date"), CONFIG["default_year"])
        if not day:
            continue
        out.append({
            "date": day,
            "claim": cell(row, "claim"),
            "brand": cell(row, "brand"),
            "city": cell(row, "city"),
            "parts": number(cell(row, "parts"), 0) or 0,
            "status": cell(row, "status"),
        })
    return out


def parse_summary(rows):
    """تبويب ملخص → أرقام اليوم + نص آخر تحديث."""
    head_at = None
    for i, row in enumerate(rows):
        if norm(row[0]) == norm("اليوم") and len(row) > 2:
            head_at = i
            break

    updated = ""
    for row in rows[: (head_at if head_at is not None else len(rows))]:
        joined = " | ".join(c for c in row if c)
        if "آخر تحديث" in joined or "اخر تحديث" in joined:
            updated = joined.split("(")[0].strip()
            break

    days = {}
    if head_at is None:
        return days, updated

    header = rows[head_at]
    col = {
        "arrived": find_column(header, ["وصل"], 1),
        "filed":   find_column(header, ["اتعمل"], 2),
        "priced":  find_column(header, ["التعاونية"], 3),
        "youssef": find_column(header, ["يوسف"], 4),
        "left":    find_column(header, ["فاضل"], 5),
        "note":    find_column(header, ["ملاحظة"], 7),
    }

    def cell(row, key):
        i = col[key]
        return row[i] if i < len(row) else ""

    for row in rows[head_at + 1:]:
        day = parse_date(row[0], CONFIG["default_year"]) if row else None
        if not day:
            continue
        days[day] = {
            "arrived": number(cell(row, "arrived")),
            "filed": number(cell(row, "filed")),
            "priced": number(cell(row, "priced")),
            "youssef": number(cell(row, "youssef")),
            "note": cell(row, "note"),
        }
    return days, updated


# ============================================================
# 4) الحساب
# ============================================================
def metrics_for(day, requests, summary_days):
    """كل أرقام يوم واحد."""
    of_day = [r for r in requests if r["date"] == day]
    m = {
        "day": day,
        "rows": len(of_day),
        "parts": sum(r["parts"] for r in of_day),
        "arrived": None, "filed": None, "priced": None, "youssef": None,
        "left": None, "pct": None, "note": "", "from_kpi": False,
    }
    if m["rows"]:
        m["avg_parts"] = round(m["parts"] / m["rows"], 1)
        m["top_brand"] = top_value(r["brand"] for r in of_day)
        m["top_city"] = top_value(r["city"] for r in of_day)
        m["problems"] = [r["claim"] or "(بدون رقم)" for r in of_day
                         if r["status"] and not norm(r["status"]).startswith(norm("تم"))]
    else:
        m["avg_parts"] = 0
        m["top_brand"] = ("", 0)
        m["top_city"] = ("", 0)
        m["problems"] = []

    kpi = summary_days.get(day)
    if kpi:
        m["from_kpi"] = True
        m["arrived"] = kpi["arrived"]
        m["filed"] = kpi["filed"]
        m["priced"] = kpi["priced"] or 0
        m["youssef"] = kpi["youssef"] or 0
        m["note"] = kpi["note"]
        if m["arrived"]:
            done = (m["filed"] or 0) + m["priced"] + m["youssef"]
            m["left"] = max(m["arrived"] - done, 0)
            m["pct"] = done / m["arrived"]
        else:
            m["left"] = 0
            m["pct"] = 1.0
    return m


def top_value(values):
    counts = {}
    for v in values:
        v = (v or "").strip()
        if v:
            counts[v] = counts.get(v, 0) + 1
    if not counts:
        return ("", 0)
    name = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return name


def percent_text(pct):
    if pct is None:
        return "—"
    return "%d%%" % round(pct * 100)


def mini_bar(pct):
    """شريط صغير جوه خانة النسبة."""
    if pct is None:
        return ""
    w = max(0, min(100, round(pct * 100)))
    return '<span class="pbar"><span style="width:%d%%"></span></span>' % w


def pick_day(arg, requests, summary_days):
    """اليوم المطلوب. لو مفيش بيانات للنهاردة، ياخد آخر يوم فيه بيانات."""
    if arg:
        day = parse_date(arg, CONFIG["default_year"])
        if not day:
            raise DataError("مش فاهم التاريخ: %s (اكتبه كده 2026-12-30)" % arg)
        return day, False
    today = datetime.date.today()
    if today in summary_days or any(r["date"] == today for r in requests):
        return today, False
    known = set(summary_days) | {r["date"] for r in requests}
    if not known:
        raise DataError("مفيش أي بيانات في الملفين")
    return max(known), True


def summary_lines(m):
    """جملتين بس: اللي حصل، واللي فاضل."""
    out = []
    if m["arrived"] is not None:
        out.append("وصل %s طلب، واتعمل منهم %s (%s)، والتعاونية كانت مسعراهم %s."
                   % (m["arrived"], m["filed"], percent_text(m["pct"]), m["priced"]))
        if m["left"]:
            out.append("فاضل %s طلب لسه محتاجين شغل." % m["left"])
        else:
            out.append("مفيش حاجة مفتوحة من طلبات اليوم.")
    elif m["rows"]:
        out.append("مفيش أرقام وارد مسجّلة لليوم ده في تبويب «ملخص».")
        out.append("اللي متسجل في تبويب «الطلبات» بتاريخ اليوم: %s صف، %s قطعة."
                   % (m["rows"], m["parts"]))
    else:
        out.append("مفيش أي حركة متسجلة في اليوم ده.")
    if m["rows"] and m["arrived"] is not None:
        out.append("وفي تبويب الطلبات اتسجل %s صف بتاريخ اليوم بإجمالي %s قطعة."
                   % (m["rows"], m["parts"]))
    return out


# ============================================================
# 5) شكل التقرير
# ============================================================
CSS = """
@page { size: A4; margin: 11mm; }
@media screen {
  body { background: #e9edf1; padding: 20px 0; }
  .page { background: #fff; padding: 12mm 11mm; border-radius: 6px;
          box-shadow: 0 2px 14px rgba(15,36,56,.14); }
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  font-family: "Noto Sans Arabic", "Segoe UI", "Tahoma", "Arial", sans-serif;
  color: #17222c; background: #ffffff; font-size: 13px; line-height: 1.65;
}
.page { width: 188mm; margin: 0 auto; }
.hdr {
  background: #0f2438; color: #fff; border-radius: 10px;
  padding: 16px 20px; display: flex; justify-content: space-between;
  align-items: center; gap: 14px;
}
.hdr h1 { font-size: 21px; margin: 2px 0 3px; font-weight: 700; }
.hdr .kicker { font-size: 10.5px; letter-spacing: .5px; color: #7fd6c6; font-weight: 700; }
.hdr .sub { font-size: 10.5px; color: #b9c7d3; }
.hdr .day { text-align: left; white-space: nowrap; }
.hdr .day .dow { font-size: 10.5px; color: #9fb3c4; }
.hdr .day .d { font-size: 17px; font-weight: 700; }
.cards { display: flex; gap: 9px; margin-top: 14px; }
.card {
  flex: 1; border-radius: 9px; padding: 12px 13px 13px;
  background: #f2f5f8; border: 1px solid #e3e9ef;
}
.card .num { font-size: 32px; font-weight: 800; line-height: 1.15; }
.card .lbl { font-size: 10.5px; color: #5b6b7a; margin-top: 1px; }
.card.c1 { background: #0f2438; border-color: #0f2438; color: #fff; }
.card.c1 .lbl { color: #a9bccd; }
.card.c2 { background: #e7f7f2; border-color: #bfe9dd; }
.card.c2 .num { color: #0b7a63; }
.card.c3 { background: #eaf1fb; border-color: #c9dcf6; }
.card.c3 .num { color: #1c5aa6; }
.card.c4 { background: #fdf1e6; border-color: #f6dcc2; }
.card.c4 .num { color: #b3600b; }
.card.c4.ok { background: #e7f7f2; border-color: #bfe9dd; }
.card.c4.ok .num { color: #0b7a63; }
.card.c5 { background: #eef4f0; border-color: #cfe3d8; }
.card.c5 .num { color: #1d6b4f; }
.bar { height: 7px; background: #dfe7ee; border-radius: 4px; margin-top: 9px; overflow: hidden; }
.bar span { display: block; height: 100%; background: #0e9f8a; border-radius: 4px; }
.bar-note { font-size: 9.5px; color: #6b7a88; margin-top: 3px; }
h2 {
  font-size: 13.5px; margin: 18px 0 8px; padding-right: 9px;
  border-right: 3px solid #0e9f8a; color: #0f2438;
}
h2 small { font-weight: 400; color: #6b7a88; font-size: 10.5px; }
.mini { display: flex; gap: 8px; }
.mini div {
  flex: 1; background: #f7f9fb; border: 1px solid #e6ecf1; border-radius: 7px;
  padding: 7px 9px; text-align: center;
}
.mini b { display: block; font-size: 15px; white-space: nowrap; color: #0f2438; }
.mini span { font-size: 10px; color: #63717f; }
table { width: 100%; border-collapse: collapse; font-size: 11px; }
thead th {
  background: #0f2438; color: #fff; font-weight: 600; padding: 6px 8px;
  text-align: right; font-size: 10.5px;
}
thead th:first-child { border-radius: 0 7px 0 0; }
thead th:last-child { border-radius: 7px 0 0 0; }
tbody td { padding: 9px 9px; border-bottom: 1px solid #e6ecf1; }
tbody tr:nth-child(even) { background: #f7f9fb; }
tbody tr.now { background: #e7f7f2; font-weight: 700; }
td.n { font-variant-numeric: tabular-nums; }
td.pct { font-weight: 700; color: #0b7a63; white-space: nowrap; }
.pbar { display: inline-block; width: 54px; height: 6px; background: #dfe7ee; border-radius: 3px;
        vertical-align: middle; margin-left: 6px; overflow: hidden; }
.pbar span { display: block; height: 100%; background: #0e9f8a; border-radius: 3px; }
.daynote { margin-top: 12px; background: #f7f9fb; border: 1px solid #e6ecf1; border-radius: 9px;
           padding: 10px 14px; font-size: 11.5px; }
.daynote b { color: #0f2438; }
.legend { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
.legend div { width: 49%; background: #f7f9fb; border: 1px solid #e6ecf1; border-radius: 7px;
              padding: 7px 10px; font-size: 11px; color: #4d5c6a; }
.legend b { color: #0f2438; font-size: 11.5px; }
.summary {
  margin-top: 14px; background: #f2f7f5; border: 1px solid #d5e7de;
  border-radius: 9px; padding: 11px 14px;
}
.summary p { margin: 0 0 4px; font-size: 12.5px; }
.summary p:last-child { margin-bottom: 0; }
.note { font-size: 9.5px; color: #6b7a88; margin-top: 6px; }
footer {
  margin-top: 12px; border-top: 1px solid #e6ecf1; padding-top: 7px;
  font-size: 9.5px; color: #7a8896; display: flex; justify-content: space-between;
}
"""


def render_html(m, table_rows, updated, used_latest):
    """يبني صفحة HTML واحدة."""
    pct = m["pct"] if m["pct"] is not None else 0
    bar = max(0, min(100, round(pct * 100)))

    left_cls = "c4 ok" if m["left"] == 0 else "c4"
    cards = [
        ("c1", "وصل", m["arrived"]),
        ("c2", "اتعمل", m["filed"]),
        ("c3", "التعاونية سعرته", m["priced"]),
        (left_cls, "فاضل", m["left"]),
        ("c5", "النسبة", percent_text(m["pct"])),
    ]
    cards_html = "".join(
        '<div class="card %s"><div class="num">%s</div><div class="lbl">%s</div></div>'
        % (cls, "—" if v is None else esc(v), esc(lbl))
        for cls, lbl, v in cards
    )

    mini = [
        ("صفوف في تبويب الطلبات", m["rows"]),
        ("إجمالي القطع", m["parts"]),
        ("متوسط القطع للطلب", m["avg_parts"]),
        ("أكتر ماركة", "%s (%s)" % (m["top_brand"][0], m["top_brand"][1]) if m["top_brand"][0] else "—"),
        ("أكتر مدينة", "%s (%s)" % (m["top_city"][0], m["top_city"][1]) if m["top_city"][0] else "—"),
        ("طلبات فيها مشكلة", len(m["problems"])),
    ]
    mini_html = "".join('<div><b>%s</b><span>%s</span></div>' % (esc(v), esc(lbl))
                        for lbl, v in mini)

    rows_html = []
    for r in table_rows:
        cls = ' class="now"' if r["day"] == m["day"] else ""
        rows_html.append(
            '<tr%s><td>%s</td><td class="n">%s</td><td class="n">%s</td>'
            '<td class="n">%s</td><td class="n">%s</td><td class="n">%s</td>'
            '<td class="pct">%s%s</td></tr>'
            % (cls, esc(ar_date(r["day"])),
               esc("—" if r["arrived"] is None else r["arrived"]),
               esc("—" if r["filed"] is None else r["filed"]),
               esc("—" if r["priced"] is None else r["priced"]),
               esc("—" if r["youssef"] is None else r["youssef"]),
               esc("—" if r["left"] is None else r["left"]),
               esc(percent_text(r["pct"])), mini_bar(r["pct"]))
        )

    sentences = "".join("<p>%s</p>" % esc(s) for s in summary_lines(m))

    if m["problems"]:
        prob = ("<div class=\"note\">طلبات مكتوب عليها مشكلة: %s</div>"
                % esc(" · ".join(m["problems"])))
    else:
        prob = ""

    day_badge = ar_date(m["day"])
    if used_latest:
        day_badge += " <span style=\"font-size:10px;color:#9fb3c4\">(آخر يوم فيه بيانات)</span>"

    note_line = ""
    if m["rows"] and m["arrived"] is not None and m["rows"] != m["filed"]:
        note_line = ("<div class=\"note\">عدد الصفوف في تبويب «الطلبات» ممكن يكون أكبر من "
                     "«اتعمل» لأن فيه طلبات من اليوم اللي قبله بتتسجل بعد نص الليل.</div>")

    day_note = ""
    if m["note"]:
        day_note = ('<div class="daynote"><b>ملاحظة اليوم من الشيت:</b> %s</div>'
                    % esc(m["note"]))

    return """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<title>تقرير يومي — طلبات التعاونية %s</title>
<style>%s</style>
</head>
<body>
<div class="page">

  <div class="hdr">
    <div>
      <div class="kicker">تقرير يومي</div>
      <h1>طلبات التعاونية — قطع غيار</h1>
      <div class="sub">بيانات من شيت المتابعة: تبويب «الطلبات» وتبويب «ملخص»</div>
    </div>
    <div class="day">
      <div class="dow">%s</div>
      <div class="d">%s</div>
    </div>
  </div>

  <div class="cards">%s</div>
  <div class="bar"><span style="width:%d%%"></span></div>
  <div class="bar-note">النسبة = (اتعمل + التعاونية سعرته + يوسف عمله) ÷ وصل</div>

  <h2>تفاصيل من تبويب الطلبات <small>— يوم %s</small></h2>
  <div class="mini">%s</div>
  %s

  <h2>آخر %d أيام</h2>
  <table>
    <thead><tr>
      <th>اليوم</th><th>وصل</th><th>اتعمل</th><th>التعاونية سعرته</th>
      <th>يوسف عمله</th><th>فاضل</th><th>النسبة</th>
    </tr></thead>
    <tbody>%s</tbody>
  </table>
  %s

  %s

  <h2>الأرقام دي معناها إيه</h2>
  <div class="legend">
    <div><b>وصل</b> — كل طلب RFQ وصل في QVM بتاريخ اليوم</div>
    <div><b>اتعمل</b> — اللي اتسجل فعلاً في تبويب «الطلبات»</div>
    <div><b>التعاونية سعرته</b> — QVM بتقول عليه متسعر، ومش من شغلنا</div>
    <div><b>فاضل</b> — وصل ناقص (اتعمل + التعاونية سعرته + يوسف عمله)</div>
  </div>

  <div class="summary">%s</div>

  <footer>
    <div>المصدر: شيت المتابعة — %s</div>
    <div>التقرير اتولّد: %s — قراءة بس، مفيش تعديل على الشيت</div>
  </footer>

</div>
</body>
</html>
""" % (esc(ar_date(m["day"])), CSS, esc(ar_day_name(m["day"])), day_badge,
       cards_html, bar, esc(ar_date(m["day"])), mini_html, prob,
       len(table_rows), "".join(rows_html), note_line, day_note, sentences,
       esc(updated or "تبويب «ملخص»"),
       esc(datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))


# ============================================================
# 6) PDF
# ============================================================
def make_pdf(html_path, pdf_path):
    """يحوّل HTML لـ PDF بـ Chrome أو Edge لو موجودين. بيرجع True/False."""
    candidates = [
        "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
        "microsoft-edge", "msedge",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    exe = None
    for c in candidates:
        found = shutil.which(c) or (c if os.path.exists(c) else None)
        if found:
            exe = found
            break
    if not exe:
        return False
    url = "file:///" + os.path.abspath(html_path).replace("\\", "/")
    cmd = [exe, "--headless", "--disable-gpu", "--no-sandbox",
           "--no-pdf-header-footer", "--print-to-pdf=" + os.path.abspath(pdf_path), url]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=120, check=False)
    except Exception:
        return False
    return os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 1000


# ============================================================
# 7) التشغيل
# ============================================================
def main():
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    p = argparse.ArgumentParser(description="تقرير يومي لطلبات التعاونية")
    p.add_argument("--date", help="اليوم المطلوب، مثال 2026-12-30 (الافتراضي: النهاردة)")
    p.add_argument("--dir", default=None, help="مجلد فيه ملفات CSV (الافتراضي: جنب السكريبت)")
    p.add_argument("--url-requests", default=CONFIG["url_requests"], help="لينك CSV لتبويب الطلبات")
    p.add_argument("--url-summary", default=CONFIG["url_summary"], help="لينك CSV لتبويب ملخص")
    p.add_argument("--out", default=None, help="مجلد الخروج (الافتراضي: نفس المجلد)")
    p.add_argument("--no-pdf", action="store_true", help="HTML بس، من غير PDF")
    args = p.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.abspath(args.dir) if args.dir else here
    out_dir = os.path.abspath(args.out) if args.out else data_dir

    src_requests = args.url_requests or resolve_path(
        data_dir, CONFIG["file_requests"], CONFIG["tab_requests"])
    src_summary = args.url_summary or resolve_path(
        data_dir, CONFIG["file_summary"], CONFIG["tab_summary"])

    try:
        requests = parse_requests(read_table(src_requests, "تبويب الطلبات"))
        summary_days, updated = parse_summary(read_table(src_summary, "تبويب ملخص"))
        day, used_latest = pick_day(args.date, requests, summary_days)
    except DataError as e:
        print("مشكلة في البيانات: %s" % e)
        print("")
        print("طريقة الحل:")
        print("  1) افتح الشيت → تبويب «%s» → ملف → تنزيل → CSV" % CONFIG["tab_requests"])
        print("     وسمّي الملف: %s" % CONFIG["file_requests"])
        print("  2) نفس الحاجة لتبويب «%s» وسمّيه: %s"
              % (CONFIG["tab_summary"], CONFIG["file_summary"]))
        print("  3) حط الملفين جنب السكريبت وشغّله تاني.")
        return 2

    m = metrics_for(day, requests, summary_days)

    # جدول آخر الأيام: الأيام اللي ليها أرقام في تبويب «ملخص»
    known = sorted(summary_days, reverse=True)
    table_days = [d for d in known if d <= day][: CONFIG["table_days"]]
    if day not in table_days:
        table_days = [day] + table_days[: CONFIG["table_days"] - 1]
    table_rows = [metrics_for(d, requests, summary_days) for d in table_days]

    html = render_html(m, table_rows, updated, used_latest)

    os.makedirs(out_dir, exist_ok=True)
    base = "%s-%s" % (CONFIG["out_prefix"], day.strftime("%Y-%m-%d"))
    html_path = os.path.join(out_dir, base + ".html")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)

    print("التقرير جاهز: %s" % html_path)
    if not args.no_pdf:
        if make_pdf(html_path, pdf_path):
            print("الـ PDF: %s" % pdf_path)
        else:
            print("مفيش Chrome/Edge عشان أطلع PDF. افتح الـ HTML واطبعه PDF (Ctrl+P).")

    print("")
    def show(v):
        return "—" if v is None else v

    print("يوم %s — وصل %s، اتعمل %s، التعاونية %s، فاضل %s، النسبة %s"
          % (ar_date(day), show(m["arrived"]), show(m["filed"]), show(m["priced"]),
             show(m["left"]), percent_text(m["pct"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
