import sqlite3


def get_db():
    return sqlite3.connect("recruitment.db")


def create_tables():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS candidates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT,
        email TEXT,
        match_score REAL,
        status TEXT,
        thread_id TEXT
    )
    """)

    conn.commit()
    conn.close()


def insert_candidate(name, email, match_score, status, thread_id):
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
    INSERT INTO candidates (name, email, match_score, status, thread_id)
    VALUES (?, ?, ?, ?, ?)
    """, (name, email, match_score, status, thread_id))

    conn.commit()
    conn.close()


def update_candidate_status(thread_id, new_status):
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
    UPDATE candidates
    SET status = ?
    WHERE thread_id = ?
    """, (new_status, thread_id))

    conn.commit()
    conn.close()

def get_dashboard_stats():
    conn = get_db()
    cur = conn.cursor()

    # Total candidates
    cur.execute("SELECT COUNT(*) FROM candidates")
    total = cur.fetchone()[0]

    # Shortlisted
    cur.execute("SELECT COUNT(*) FROM candidates WHERE status = 'Shortlisted'")
    shortlisted = cur.fetchone()[0]

    # Rejected
    cur.execute("SELECT COUNT(*) FROM candidates WHERE status = 'Rejected'")
    rejected = cur.fetchone()[0]

    # Email Sent
    cur.execute("SELECT COUNT(*) FROM candidates WHERE status = 'Email Sent'")
    email_sent = cur.fetchone()[0]

    # Average match score
    cur.execute("SELECT AVG(match_score) FROM candidates")
    avg_score = cur.fetchone()[0]
    avg_score = round(avg_score, 2) if avg_score else 0

    conn.close()

    return {
        "total": total,
        "shortlisted": shortlisted,
        "rejected": rejected,
        "email_sent": email_sent,
        "avg_score": avg_score
    }
