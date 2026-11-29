import os
import time
from datetime import datetime
from flask import Flask, request, jsonify

app = Flask(__name__)


@app.route("/api/check-subscriptions", methods=["POST"])
def check_subscriptions():
    start_ts = time.perf_counter()
    data = request.get_json(silent=True) or {}
    subs = data.get("subscriptions", [])
    days_threshold = int(data.get("days_threshold", 5))

    if not isinstance(subs, list):
        return jsonify({"error": "subscriptions ro'yxat bo'lishi kerak"}), 400

    today = datetime.today().date()
    reminders = []

    for item in subs:
        end_str = item.get("end_date")
        if not end_str:
            continue
        try:
            end_dt = datetime.strptime(end_str, "%Y-%m-%d").date()
        except ValueError:
            continue

        days_left = (end_dt - today).days
        if days_left <= days_threshold:
            status = "Muddati o'tgan!" if days_left < 0 else f"{days_left} kun qoldi"
            reminders.append({
                "member_name": item.get("member_name", "Noma'lum"),
                "phone": item.get("phone", ""),
                "training_title": item.get("training_title", ""),
                "end_date": end_str,
                "days_left": days_left,
                "status": status
            })

    elapsed_ms = round((time.perf_counter() - start_ts) * 1000, 2)
    return jsonify({
        "count": len(reminders),
        "processing_time_ms": elapsed_ms,
        "reminders": reminders
    }), 200


if __name__ == "__main__":
    port = int(os.getenv("REMINDER_PORT", "5001"))
    app.run(host="0.0.0.0", port=port, debug=True)