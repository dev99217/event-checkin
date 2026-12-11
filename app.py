import os
import sqlite3
from functools import wraps

from flask import (
    Flask, g, redirect, render_template, request, session, url_for, flash
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "checkin.db")

app = Flask(__name__)
app.secret_key = "dev-secret-change-me"  # на проде заменить


# ---------- БД ----------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    with sqlite3.connect(DB_PATH) as db:
        with open(os.path.join(BASE_DIR, "schema.sql"), encoding="utf-8") as f:
            db.executescript(f.read())
        # дефолтные пользователи — идемпотентно
        db.execute(
            "INSERT OR IGNORE INTO users (username, password_hash, role) VALUES (?,?,?)",
            ("admin", generate_password_hash("admin"), "admin"),
        )
        db.execute(
            "INSERT OR IGNORE INTO users (username, password_hash, role) VALUES (?,?,?)",
            ("user", generate_password_hash("user"), "user"),
        )
        db.commit()


# ---------- Авторизация ----------
def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return wrapper


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if row and check_password_hash(row["password_hash"], password):
            session.clear()
            session["user_id"] = row["id"]
            session["username"] = row["username"]
            session["role"] = row["role"]
            return redirect(url_for("events"))
        flash("Неверный логин или пароль")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------- Мероприятия ----------
@app.route("/")
@login_required
def events():
    db = get_db()
    rows = db.execute(
        """
        SELECT e.id, e.event_date, t.id AS type_id, t.name AS type_name,
               (SELECT COUNT(*) FROM visitors v WHERE v.event_id = e.id) AS visitors_count
        FROM events e
        JOIN event_types t ON t.id = e.type_id
        ORDER BY t.name, e.event_date
        """
    ).fetchall()
    types = db.execute("SELECT * FROM event_types ORDER BY name").fetchall()
    return render_template("events.html", rows=rows, types=types)


@app.route("/events/add", methods=["POST"])
@login_required
def add_event():
    type_name = request.form.get("type_name", "").strip()
    event_date = request.form.get("event_date", "").strip()
    if not type_name or not event_date:
        flash("Заполните название типа и дату")
        return redirect(url_for("events"))
    db = get_db()
    row = db.execute("SELECT id FROM event_types WHERE name = ?", (type_name,)).fetchone()
    if row:
        type_id = row["id"]
    else:
        cur = db.execute("INSERT INTO event_types (name) VALUES (?)", (type_name,))
        type_id = cur.lastrowid
    try:
        db.execute(
            "INSERT INTO events (type_id, event_date) VALUES (?,?)",
            (type_id, event_date),
        )
        db.commit()
    except sqlite3.IntegrityError:
        flash("Такое мероприятие (тип + дата) уже существует")
    return redirect(url_for("events"))


@app.route("/events/<int:event_id>")
@login_required
def event_detail(event_id):
    db = get_db()
    event = db.execute(
        """
        SELECT e.id, e.event_date, t.id AS type_id, t.name AS type_name
        FROM events e JOIN event_types t ON t.id = e.type_id
        WHERE e.id = ?
        """, (event_id,)
    ).fetchone()
    if not event:
        flash("Мероприятие не найдено")
        return redirect(url_for("events"))

    q = request.args.get("q", "").strip()
    params = [event_id]
    sql = "SELECT * FROM visitors WHERE event_id = ?"
    if q:
        sql += " AND (last_name LIKE ? OR first_name LIKE ? OR middle_name LIKE ?)"
        like = f"%{q}%"
        params += [like, like, like]
    sql += " ORDER BY last_name, first_name, middle_name"
    visitors = db.execute(sql, params).fetchall()

    total = db.execute(
        "SELECT COALESCE(SUM(check_amount), 0) AS s FROM visitors WHERE event_id = ?",
        (event_id,)
    ).fetchone()["s"]

    earlier = db.execute(
        """
        SELECT DISTINCT v.last_name, COALESCE(v.first_name,'') AS first_name,
                        COALESCE(v.middle_name,'') AS middle_name
        FROM visitors v
        JOIN events e ON e.id = v.event_id
        WHERE e.type_id = ? AND e.event_date < ?
        """, (event["type_id"], event["event_date"])
    ).fetchall()
    seen = {(r["last_name"], r["first_name"], r["middle_name"]) for r in earlier}

    visitors_view = []
    for v in visitors:
        key = (v["last_name"], v["first_name"] or "", v["middle_name"] or "")
        visitors_view.append({"row": v, "is_new": key not in seen})

    return render_template(
        "event_detail.html",
        event=event, visitors=visitors_view, total=total, q=q
    )


# ---------- Посетители ----------
def _get_event_or_404(event_id):
    db = get_db()
    event = db.execute(
        """
        SELECT e.id, e.event_date, t.id AS type_id, t.name AS type_name
        FROM events e JOIN event_types t ON t.id = e.type_id
        WHERE e.id = ?
        """, (event_id,)
    ).fetchone()
    if not event:
        flash("Мероприятие не найдено")
        return None
    return event


def _read_visitor_form():
    """Читает и валидирует поля формы. Возвращает (данные, ошибка)."""
    last_name = request.form.get("last_name", "").strip()
    first_name = request.form.get("first_name", "").strip() or None
    middle_name = request.form.get("middle_name", "").strip() or None
    check_raw = request.form.get("check_amount", "").strip().replace(",", ".")
    file_url = request.form.get("file_url", "").strip() or None

    if not last_name:
        return None, "Фамилия обязательна"
    try:
        check_amount = float(check_raw) if check_raw else 0.0
    except ValueError:
        return None, "Чек должен быть числом"
    if check_amount < 0:
        return None, "Чек не может быть отрицательным"

    return {
        "last_name": last_name,
        "first_name": first_name,
        "middle_name": middle_name,
        "check_amount": check_amount,
        "file_url": file_url,
    }, None


@app.route("/events/<int:event_id>/visitors/add", methods=["GET", "POST"])
@login_required
def add_visitor(event_id):
    event = _get_event_or_404(event_id)
    if not event:
        return redirect(url_for("events"))

    if request.method == "POST":
        data, error = _read_visitor_form()
        if error:
            flash(error)
            return render_template(
                "visitor_form.html", event=event, visitor=None,
                form=request.form, mode="add"
            )
        db = get_db()
        db.execute(
            """
            INSERT INTO visitors
              (event_id, last_name, first_name, middle_name, check_amount, file_url)
            VALUES (?,?,?,?,?,?)
            """,
            (event_id, data["last_name"], data["first_name"], data["middle_name"],
             data["check_amount"], data["file_url"]),
        )
        db.commit()
        flash("Посетитель добавлен")
        return redirect(url_for("event_detail", event_id=event_id))

    return render_template(
        "visitor_form.html", event=event, visitor=None, form={}, mode="add"
    )


@app.route("/visitors/<int:visitor_id>/edit", methods=["GET", "POST"])
@login_required
def edit_visitor(visitor_id):
    db = get_db()
    visitor = db.execute("SELECT * FROM visitors WHERE id = ?", (visitor_id,)).fetchone()
    if not visitor:
        flash("Посетитель не найден")
        return redirect(url_for("events"))
    event = _get_event_or_404(visitor["event_id"])
    if not event:
        return redirect(url_for("events"))

    if request.method == "POST":
        data, error = _read_visitor_form()
        if error:
            flash(error)
            return render_template(
                "visitor_form.html", event=event, visitor=visitor,
                form=request.form, mode="edit"
            )
        db.execute(
            """
            UPDATE visitors SET
              last_name = ?, first_name = ?, middle_name = ?,
              check_amount = ?, file_url = ?
            WHERE id = ?
            """,
            (data["last_name"], data["first_name"], data["middle_name"],
             data["check_amount"], data["file_url"], visitor_id),
        )
        db.commit()
        flash("Посетитель обновлён")
        return redirect(url_for("event_detail", event_id=event["id"]))

    return render_template(
        "visitor_form.html", event=event, visitor=visitor, form={}, mode="edit"
    )


@app.route("/visitors/<int:visitor_id>/delete", methods=["POST"])
@login_required
def delete_visitor(visitor_id):
    db = get_db()
    visitor = db.execute("SELECT * FROM visitors WHERE id = ?", (visitor_id,)).fetchone()
    if not visitor:
        flash("Посетитель не найден")
        return redirect(url_for("events"))
    db.execute("DELETE FROM visitors WHERE id = ?", (visitor_id,))
    db.commit()
    flash("Посетитель удалён")
    return redirect(url_for("event_detail", event_id=visitor["event_id"]))


if __name__ == "__main__":
    init_db()
    app.run(debug=True)