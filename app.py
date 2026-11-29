import os
import sqlite3
import time
import tracemalloc
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash
from dotenv import load_dotenv
import requests

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "default_secret_key")
DB_NAME = os.getenv("DATABASE_URL", "sport_club.db")
REMINDER_SERVICE_URL = os.getenv(
    "REMINDER_SERVICE_URL",
    "http://127.0.0.1:5001/api/check-subscriptions"
)


def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS coaches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            specialty TEXT NOT NULL,
            phone TEXT NOT NULL
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            joined_at TEXT NOT NULL
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS trainings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            coach_id INTEGER NOT NULL,
            schedule_time TEXT NOT NULL,
            FOREIGN KEY (coach_id) REFERENCES coaches(id) ON DELETE CASCADE
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_id INTEGER NOT NULL,
            training_id INTEGER NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            FOREIGN KEY (member_id) REFERENCES members(id) ON DELETE CASCADE,
            FOREIGN KEY (training_id) REFERENCES trainings(id) ON DELETE CASCADE
        );
    """)

    cur.execute("SELECT COUNT(*) FROM coaches")
    if cur.fetchone()[0] == 0:
        cur.execute(
            "INSERT INTO coaches (full_name, specialty, phone) VALUES (?, ?, ?)",
            ("Alisher Karimov", "Fitnes va Kuch mashqlari", "+998901234567")
        )
        cur.execute(
            "INSERT INTO coaches (full_name, specialty, phone) VALUES (?, ?, ?)",
            ("Dilnoza Rahimova", "Yoga va Pilates", "+998907654321")
        )
        cur.execute(
            "INSERT INTO trainings (title, coach_id, schedule_time) VALUES (?, ?, ?)",
            ("Kuch mashg'uloti (Zal A)", 1, "Du-Chor-Ju 18:00")
        )
        cur.execute(
            "INSERT INTO trainings (title, coach_id, schedule_time) VALUES (?, ?, ?)",
            ("Ertalabki Yoga", 2, "Se-Pay-Sha 09:00")
        )

    conn.commit()
    conn.close()


def _fallback_reminders(subscriptions_rows, days_threshold=5):
    today = datetime.today().date()
    reminders = []
    for sub in subscriptions_rows:
        end_dt = datetime.strptime(sub["end_date"], "%Y-%m-%d").date()
        days_left = (end_dt - today).days
        if days_left <= days_threshold:
            status = "Muddati o'tgan!" if days_left < 0 else f"{days_left} kun qoldi"
            reminders.append({
                "member_name": sub["member_name"],
                "phone": sub["phone"],
                "training_title": sub["training_title"],
                "end_date": sub["end_date"],
                "days_left": days_left,
                "status": status
            })
    return reminders


def fetch_reminders_from_service(subscriptions_rows, days_threshold=5):
    payload = {
        "days_threshold": days_threshold,
        "subscriptions": [
            {
                "member_name": row["member_name"],
                "phone": row["phone"],
                "training_title": row["training_title"],
                "end_date": row["end_date"],
            }
            for row in subscriptions_rows
        ]
    }

    start_call = time.perf_counter()
    try:
        resp = requests.post(REMINDER_SERVICE_URL, json=payload, timeout=2)
        resp.raise_for_status()
        data = resp.json()
        roundtrip_ms = round((time.perf_counter() - start_call) * 1000, 2)
        service_ms = data.get("processing_time_ms")
        return data.get("reminders", []), {
            "source": "reminder_service",
            "roundtrip_ms": roundtrip_ms,
            "service_ms": service_ms,
        }
    except requests.RequestException:
        roundtrip_ms = round((time.perf_counter() - start_call) * 1000, 2)
        return _fallback_reminders(subscriptions_rows, days_threshold), {
            "source": "local_fallback",
            "roundtrip_ms": roundtrip_ms,
            "service_ms": None,
        }


@app.route("/")
def index():
    tracemalloc.start()
    req_start = time.perf_counter()
    print("[DEBUG] GET / so'rovi qabul qilindi", flush=True)

    search_query = request.args.get("q", "").strip()
    conn = get_db()

    coaches = conn.execute("SELECT * FROM coaches").fetchall()
    trainings = conn.execute("""
        SELECT t.*, c.full_name AS coach_name
        FROM trainings t
        JOIN coaches c ON t.coach_id = c.id
    """).fetchall()

    if search_query:
        members = conn.execute(
            "SELECT * FROM members WHERE full_name LIKE ? OR phone LIKE ? ORDER BY id DESC",
            (f"%{search_query}%", f"%{search_query}%")
        ).fetchall()
    else:
        members = conn.execute("SELECT * FROM members ORDER BY id DESC").fetchall()

    subscriptions = conn.execute("""
        SELECT s.id, m.full_name AS member_name, m.phone, t.title AS training_title,
               s.start_date, s.end_date
        FROM subscriptions s
        JOIN members m ON s.member_id = m.id
        JOIN trainings t ON s.training_id = t.id
        ORDER BY s.end_date ASC
    """).fetchall()

    reminders, metrics = fetch_reminders_from_service(subscriptions, days_threshold=5)
    conn.close()

    total_ms = round((time.perf_counter() - req_start) * 1000, 2)
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    peak_kb = round(peak_bytes / 1024, 2)
    metrics["total_ms"] = total_ms
    metrics["peak_mem_kb"] = peak_kb

    print(
        f"[METRIC] route=/ source={metrics['source']} "
        f"service_ms={metrics['service_ms']} roundtrip_ms={metrics['roundtrip_ms']} "
        f"total_ms={total_ms} peak_mem_kb={peak_kb}",
        flush=True
    )

    return render_template(
        "index.html",
        coaches=coaches,
        trainings=trainings,
        members=members,
        subscriptions=subscriptions,
        reminders=reminders,
        search_query=search_query,
        metrics=metrics
    )


@app.route("/coaches/add", methods=["POST"])
def add_coach():
    full_name = request.form.get("full_name", "").strip()
    specialty = request.form.get("specialty", "").strip()
    phone = request.form.get("phone", "").strip()

    if not full_name or not specialty or not phone:
        flash("Barcha maydonlarni to'ldiring!", "danger")
        return redirect(url_for("index"))

    conn = get_db()
    conn.execute(
        "INSERT INTO coaches (full_name, specialty, phone) VALUES (?, ?, ?)",
        (full_name, specialty, phone)
    )
    conn.commit()
    conn.close()
    flash("Murabbiy muvaffaqiyatli qo'shildi.", "success")
    return redirect(url_for("index"))


@app.route("/members/add", methods=["POST"])
def add_member():
    full_name = request.form.get("full_name", "").strip()
    phone = request.form.get("phone", "").strip()

    if len(full_name) < 3 or len(phone) < 7:
        flash("A'zo ismi yoki telefon raqami noto'g'ri kiritildi!", "danger")
        return redirect(url_for("index"))

    joined_at = datetime.today().strftime("%Y-%m-%d")
    conn = get_db()
    conn.execute(
        "INSERT INTO members (full_name, phone, joined_at) VALUES (?, ?, ?)",
        (full_name, phone, joined_at)
    )
    conn.commit()
    conn.close()
    flash("Yangi a'zo ro'yxatga olindi.", "success")
    return redirect(url_for("index"))


@app.route("/subscriptions/add", methods=["POST"])
def add_subscription():
    member_id = request.form.get("member_id")
    training_id = request.form.get("training_id")
    days = request.form.get("days", "30")

    if not member_id or not training_id or not days.isdigit() or int(days) <= 0:
        flash("Abonement ma'lumotlari noto'g'ri!", "danger")
        return redirect(url_for("index"))

    start_date = datetime.today().date()
    end_date = start_date + timedelta(days=int(days))

    conn = get_db()
    conn.execute(
        "INSERT INTO subscriptions (member_id, training_id, start_date, end_date) VALUES (?, ?, ?, ?)",
        (member_id, training_id, start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d"))
    )
    conn.commit()
    conn.close()
    flash("Abonement muvaffaqiyatli rasmiylashtirildi.", "success")
    return redirect(url_for("index"))


@app.route("/subscriptions/extend/<int:sub_id>", methods=["POST"])
def extend_subscription(sub_id):
    conn = get_db()
    sub = conn.execute("SELECT end_date FROM subscriptions WHERE id = ?", (sub_id,)).fetchone()
    if sub:
        current_end = datetime.strptime(sub["end_date"], "%Y-%m-%d").date()
        new_end = current_end + timedelta(days=30)
        conn.execute(
            "UPDATE subscriptions SET end_date = ? WHERE id = ?",
            (new_end.strftime("%Y-%m-%d"), sub_id)
        )
        conn.commit()
        flash("Abonement muddati 30 kunga uzaytirildi.", "info")
    conn.close()
    return redirect(url_for("index"))


@app.route("/subscriptions/delete/<int:sub_id>", methods=["POST"])
def delete_subscription(sub_id):
    conn = get_db()
    conn.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,))
    conn.commit()
    conn.close()
    flash("Abonement o'chirildi.", "warning")
    return redirect(url_for("index"))


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=True, use_reloader=False)