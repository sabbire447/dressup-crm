import os
import sqlite3
import functools
from datetime import datetime, date, timedelta
from flask import Flask, request, jsonify, session, send_from_directory, g

APP_PASSWORD = os.environ.get("CRM_PASSWORD", "dressup2026")
SECRET_KEY = os.environ.get("CRM_SECRET_KEY", "change-this-secret-key-please")
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crm.db")

app = Flask(__name__, static_folder="static", static_url_path="")
app.secret_key = SECRET_KEY


# ---------------------------------------------------------------- DB helpers
def get_db():
    db = getattr(g, "_db", None)
    if db is None:
        db = g._db = sqlite3.connect(DB_PATH)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
    return db


@app.teardown_appcontext
def close_db(exception):
    db = getattr(g, "_db", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            status TEXT DEFAULT 'To Do',
            priority TEXT DEFAULT 'Medium',
            assigned_to INTEGER,
            assigned_by TEXT DEFAULT '',
            due_date TEXT,
            tags TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS team_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            role TEXT DEFAULT '',
            avatar_url TEXT DEFAULT '',
            email TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            author TEXT DEFAULT '',
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS kb_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            category TEXT DEFAULT 'General',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS scheduled_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            notes TEXT DEFAULT '',
            remind_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS activity_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            details TEXT DEFAULT '',
            timestamp TEXT NOT NULL
        );
        """
    )
    db.commit()
    db.close()


def log_activity(action, details=""):
    db = get_db()
    db.execute(
        "INSERT INTO activity_log (action, details, timestamp) VALUES (?, ?, ?)",
        (action, details, datetime.utcnow().isoformat()),
    )
    db.commit()


def row_to_dict(row):
    return dict(row) if row else None


# ---------------------------------------------------------------- Auth
def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("logged_in"):
            return jsonify({"error": "unauthorized"}), 401
        return view(*args, **kwargs)

    return wrapped


@app.route("/api/login", methods=["POST"])
def login():
    data = request.get_json(force=True, silent=True) or {}
    if data.get("password") == APP_PASSWORD:
        session["logged_in"] = True
        session.permanent = True
        return jsonify({"ok": True})
    return jsonify({"error": "invalid password"}), 401


@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/session")
def check_session():
    return jsonify({"logged_in": bool(session.get("logged_in"))})


# ---------------------------------------------------------------- Frontend
@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# ---------------------------------------------------------------- Stats
@app.route("/api/stats")
@login_required
def stats():
    db = get_db()
    total = db.execute("SELECT COUNT(*) c FROM tasks").fetchone()["c"]
    in_progress = db.execute(
        "SELECT COUNT(*) c FROM tasks WHERE status='In Progress'"
    ).fetchone()["c"]
    today = date.today().isoformat()
    overdue = db.execute(
        "SELECT COUNT(*) c FROM tasks WHERE due_date < ? AND status != 'Done'",
        (today,),
    ).fetchone()["c"]
    week_ago = (date.today() - timedelta(days=7)).isoformat()
    done_week = db.execute(
        "SELECT COUNT(*) c FROM tasks WHERE status='Done' AND updated_at >= ?",
        (week_ago,),
    ).fetchone()["c"]
    return jsonify(
        {
            "total": total,
            "in_progress": in_progress,
            "overdue": overdue,
            "done_this_week": done_week,
        }
    )


@app.route("/api/activity")
@login_required
def activity():
    db = get_db()
    limit = int(request.args.get("limit", 5))
    rows = db.execute(
        "SELECT * FROM activity_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


# ---------------------------------------------------------------- Tasks
@app.route("/api/tasks", methods=["GET"])
@login_required
def get_tasks():
    db = get_db()
    rows = db.execute("SELECT * FROM tasks ORDER BY id DESC").fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.route("/api/tasks/<int:task_id>", methods=["GET"])
@login_required
def get_task(task_id):
    db = get_db()
    row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not row:
        return jsonify({"error": "not found"}), 404
    return jsonify(row_to_dict(row))


@app.route("/api/tasks", methods=["POST"])
@login_required
def create_task():
    data = request.get_json(force=True)
    now = datetime.utcnow().isoformat()
    db = get_db()
    cur = db.execute(
        """INSERT INTO tasks (title, description, status, priority, assigned_to,
           assigned_by, due_date, tags, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            data.get("title", "Untitled"),
            data.get("description", ""),
            data.get("status", "To Do"),
            data.get("priority", "Medium"),
            data.get("assigned_to"),
            data.get("assigned_by", ""),
            data.get("due_date"),
            data.get("tags", ""),
            now,
            now,
        ),
    )
    db.commit()
    log_activity("task_created", data.get("title", "Untitled"))
    return jsonify({"id": cur.lastrowid})


@app.route("/api/tasks/<int:task_id>", methods=["PUT"])
@login_required
def update_task(task_id):
    data = request.get_json(force=True)
    db = get_db()
    existing = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not existing:
        return jsonify({"error": "not found"}), 404
    fields = [
        "title",
        "description",
        "status",
        "priority",
        "assigned_to",
        "assigned_by",
        "due_date",
        "tags",
    ]
    updates = {f: data.get(f, existing[f]) for f in fields}
    now = datetime.utcnow().isoformat()
    db.execute(
        """UPDATE tasks SET title=?, description=?, status=?, priority=?,
           assigned_to=?, assigned_by=?, due_date=?, tags=?, updated_at=?
           WHERE id=?""",
        (*updates.values(), now, task_id),
    )
    db.commit()
    if data.get("status") and data.get("status") != existing["status"]:
        log_activity("status_changed", f"{existing['title']} -> {data.get('status')}")
    else:
        log_activity("task_updated", updates["title"])
    return jsonify({"ok": True})


@app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
@login_required
def delete_task(task_id):
    db = get_db()
    row = db.execute("SELECT title FROM tasks WHERE id=?", (task_id,)).fetchone()
    db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    db.commit()
    if row:
        log_activity("task_deleted", row["title"])
    return jsonify({"ok": True})


# ---------------------------------------------------------------- Comments
@app.route("/api/tasks/<int:task_id>/comments", methods=["GET"])
@login_required
def get_comments(task_id):
    db = get_db()
    rows = db.execute(
        "SELECT * FROM comments WHERE task_id=? ORDER BY id ASC", (task_id,)
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.route("/api/tasks/<int:task_id>/comments", methods=["POST"])
@login_required
def add_comment(task_id):
    data = request.get_json(force=True)
    now = datetime.utcnow().isoformat()
    db = get_db()
    cur = db.execute(
        "INSERT INTO comments (task_id, author, content, created_at) VALUES (?, ?, ?, ?)",
        (task_id, data.get("author", "You"), data.get("content", ""), now),
    )
    db.commit()
    log_activity("comment_added", f"on task #{task_id}")
    return jsonify({"id": cur.lastrowid})


# ---------------------------------------------------------------- Team
@app.route("/api/team", methods=["GET"])
@login_required
def get_team():
    db = get_db()
    rows = db.execute("SELECT * FROM team_members ORDER BY id ASC").fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.route("/api/team", methods=["POST"])
@login_required
def add_team_member():
    data = request.get_json(force=True)
    name = data.get("name", "Unnamed")
    avatar = data.get("avatar_url") or f"https://api.dicebear.com/7.x/adventurer/svg?seed={name}"
    db = get_db()
    cur = db.execute(
        "INSERT INTO team_members (name, role, avatar_url, email) VALUES (?, ?, ?, ?)",
        (name, data.get("role", ""), avatar, data.get("email", "")),
    )
    db.commit()
    log_activity("team_member_added", name)
    return jsonify({"id": cur.lastrowid})


@app.route("/api/team/<int:member_id>", methods=["PUT"])
@login_required
def update_team_member(member_id):
    data = request.get_json(force=True)
    db = get_db()
    existing = db.execute("SELECT * FROM team_members WHERE id=?", (member_id,)).fetchone()
    if not existing:
        return jsonify({"error": "not found"}), 404
    name = data.get("name", existing["name"])
    role = data.get("role", existing["role"])
    avatar = data.get("avatar_url", existing["avatar_url"])
    email = data.get("email", existing["email"])
    db.execute(
        "UPDATE team_members SET name=?, role=?, avatar_url=?, email=? WHERE id=?",
        (name, role, avatar, email, member_id),
    )
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/team/<int:member_id>", methods=["DELETE"])
@login_required
def delete_team_member(member_id):
    db = get_db()
    db.execute("DELETE FROM team_members WHERE id=?", (member_id,))
    db.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- Notes
@app.route("/api/notes", methods=["GET"])
@login_required
def get_notes():
    db = get_db()
    rows = db.execute("SELECT * FROM notes ORDER BY updated_at DESC").fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.route("/api/notes", methods=["POST"])
@login_required
def create_note():
    data = request.get_json(force=True)
    now = datetime.utcnow().isoformat()
    db = get_db()
    cur = db.execute(
        "INSERT INTO notes (title, content, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (data.get("title", "Untitled note"), data.get("content", ""), now, now),
    )
    db.commit()
    log_activity("note_created", data.get("title", "Untitled note"))
    return jsonify({"id": cur.lastrowid})


@app.route("/api/notes/<int:note_id>", methods=["PUT"])
@login_required
def update_note(note_id):
    data = request.get_json(force=True)
    now = datetime.utcnow().isoformat()
    db = get_db()
    db.execute(
        "UPDATE notes SET title=?, content=?, updated_at=? WHERE id=?",
        (data.get("title", "Untitled note"), data.get("content", ""), now, note_id),
    )
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/notes/<int:note_id>", methods=["DELETE"])
@login_required
def delete_note(note_id):
    db = get_db()
    db.execute("DELETE FROM notes WHERE id=?", (note_id,))
    db.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- Knowledge base
@app.route("/api/kb", methods=["GET"])
@login_required
def get_kb():
    db = get_db()
    q = request.args.get("q", "").strip()
    if q:
        like = f"%{q}%"
        rows = db.execute(
            "SELECT * FROM kb_entries WHERE title LIKE ? OR content LIKE ? ORDER BY category, id",
            (like, like),
        ).fetchall()
    else:
        rows = db.execute("SELECT * FROM kb_entries ORDER BY category, id").fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.route("/api/kb", methods=["POST"])
@login_required
def create_kb():
    data = request.get_json(force=True)
    now = datetime.utcnow().isoformat()
    db = get_db()
    cur = db.execute(
        "INSERT INTO kb_entries (title, content, category, created_at) VALUES (?, ?, ?, ?)",
        (data.get("title", "Untitled"), data.get("content", ""), data.get("category", "General"), now),
    )
    db.commit()
    log_activity("kb_entry_added", data.get("title", "Untitled"))
    return jsonify({"id": cur.lastrowid})


@app.route("/api/kb/<int:entry_id>", methods=["PUT"])
@login_required
def update_kb(entry_id):
    data = request.get_json(force=True)
    db = get_db()
    db.execute(
        "UPDATE kb_entries SET title=?, content=?, category=? WHERE id=?",
        (data.get("title", "Untitled"), data.get("content", ""), data.get("category", "General"), entry_id),
    )
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/kb/<int:entry_id>", methods=["DELETE"])
@login_required
def delete_kb(entry_id):
    db = get_db()
    db.execute("DELETE FROM kb_entries WHERE id=?", (entry_id,))
    db.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- Scheduled / reminders
@app.route("/api/scheduled", methods=["GET"])
@login_required
def get_scheduled():
    db = get_db()
    rows = db.execute(
        "SELECT * FROM scheduled_items ORDER BY remind_at ASC"
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.route("/api/scheduled", methods=["POST"])
@login_required
def create_scheduled():
    data = request.get_json(force=True)
    now = datetime.utcnow().isoformat()
    db = get_db()
    cur = db.execute(
        "INSERT INTO scheduled_items (title, notes, remind_at, created_at) VALUES (?, ?, ?, ?)",
        (data.get("title", "Reminder"), data.get("notes", ""), data.get("remind_at"), now),
    )
    db.commit()
    log_activity("reminder_created", data.get("title", "Reminder"))
    return jsonify({"id": cur.lastrowid})


@app.route("/api/scheduled/<int:item_id>", methods=["DELETE"])
@login_required
def delete_scheduled(item_id):
    db = get_db()
    db.execute("DELETE FROM scheduled_items WHERE id=?", (item_id,))
    db.commit()
    return jsonify({"ok": True})


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8090)))
else:
    init_db()
