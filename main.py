from dotenv import load_dotenv
load_dotenv()

import os
import sys
import uuid
import smtplib
from flask import Flask, render_template, request, jsonify, session, redirect, url_for
from email.mime.text import MIMEText

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from typing import TypedDict, Annotated, List, Dict
import operator

# ✅ DATABASE
from database import create_tables, insert_candidate, update_candidate_status, get_dashboard_stats

project_root = os.path.dirname(os.path.abspath(__file__))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from src.utils.pdf_parser import parse_pdf_from_path
from src.agents.job_posting_agent import generate_jd_from_notes
from src.agents.resume_screening_agent import screen_resume_node
from src.agents.candidate_communication_agent import (
    draft_email_node,
    refine_email_with_feedback
)
from src.agents.rejection_email_agent import draft_rejection_node
from src.agents.summarization_agent import summarize_candidate_profile_node

app = Flask(__name__)

# 🔐 SECRET KEY
app.secret_key = "ai_recruitment_secure_2026"

# 🔐 Recruiter Credentials
RECRUITER_USERNAME = "janani"
RECRUITER_PASSWORD = "admin123"

# ✅ CREATE TABLES
create_tables()

UPLOAD_FOLDER = 'uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER


# ---------------- EMAIL SENDER NODE ----------------
def send_email_node(state):
    drafted_email = state.get("drafted_email", {})
    recipient_email = state.get("screening_results", {}).get("candidateEmail")
    thread_id = state.get("thread_id")

    if not drafted_email or not recipient_email or "subject" not in drafted_email:
        return {"final_status": "Failed: Missing email subject, content, or recipient."}

    smtp_server = os.getenv("SMTP_SERVER")
    smtp_port = int(os.getenv("SMTP_PORT", 587))
    smtp_user = os.getenv("SMTP_EMAIL")
    smtp_password = os.getenv("SMTP_PASSWORD")

    try:
        msg = MIMEText(drafted_email["body"], "html")
        msg["Subject"] = drafted_email["subject"]
        msg["From"] = smtp_user
        msg["To"] = recipient_email

        with smtplib.SMTP(smtp_server, smtp_port) as server:
            server.starttls()
            server.login(smtp_user, smtp_password)
            server.send_message(msg)

        if thread_id:
            update_candidate_status(thread_id, "Email Sent")

        return {"final_status": "Email Sent Successfully"}

    except Exception as e:
        return {"final_status": f"Failed to send email: {e}"}


# ---------------- AGENT STATE ----------------
class AgentState(TypedDict):
    job_description: str
    resume_content: str
    screening_results: dict
    candidate_summary: dict
    drafted_email: Dict[str, str]
    final_status: str
    thread_id: str
    messages: Annotated[List[str], operator.add]


# ---------------- WORKFLOW ----------------
workflow = StateGraph(AgentState)

workflow.add_node("resume_screener", screen_resume_node)
workflow.add_node("profile_summarizer", summarize_candidate_profile_node)
workflow.add_node("invitation_drafter", draft_email_node)
workflow.add_node("rejection_drafter", draft_rejection_node)
workflow.add_node("email_sender", send_email_node)

workflow.set_entry_point("resume_screener")
workflow.add_edge("resume_screener", "profile_summarizer")


def route_after_screening_and_summary(state):
    match_score = state.get("screening_results", {}).get("matchScore", 0)
    return "invitation_drafter" if match_score >= 70 else "rejection_drafter"


workflow.add_conditional_edges(
    "profile_summarizer",
    route_after_screening_and_summary,
    {
        "invitation_drafter": "invitation_drafter",
        "rejection_drafter": "rejection_drafter",
    },
)

workflow.add_edge("invitation_drafter", "email_sender")
workflow.add_edge("rejection_drafter", "email_sender")
workflow.add_edge("email_sender", END)

checkpointer = MemorySaver()

recruitment_graph = workflow.compile(
    checkpointer=checkpointer,
    interrupt_before=["email_sender"]
)


# ---------------- AUTH ROUTES ----------------

@app.route("/", methods=["GET"])
def home():
    if session.get("logged_in"):
        return redirect(url_for("index"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")

        if username == RECRUITER_USERNAME and password == RECRUITER_PASSWORD:
            session["logged_in"] = True
            session["username"] = username
            return redirect(url_for("index"))
        else:
            return render_template("login.html", error="Invalid credentials")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------- PROTECTED PAGES ----------------

@app.route("/index")
def index():
    if not session.get("logged_in"):
        return redirect(url_for("login"))
    return render_template("index.html")


@app.route("/dashboard")
def dashboard():
    if not session.get("logged_in"):
        return redirect(url_for("login"))

    stats = get_dashboard_stats()
    return render_template("dashboard.html", stats=stats)


# ---------------- API ROUTES ----------------

@app.route("/generate_jd", methods=["POST"])
def generate_jd():
    if not session.get("logged_in"):
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json()
    notes = data.get("notes")

    if not notes:
        return jsonify({"error": "No notes were provided."}), 400

    try:
        generated_jd = generate_jd_from_notes(notes)
        return jsonify({"job_description": generated_jd})
    except Exception:
        return jsonify({"error": "Internal server error"}), 500


@app.route("/process", methods=["POST"])
def process():
    if not session.get("logged_in"):
        return jsonify({"error": "Unauthorized"}), 401

    job_description_text = request.form.get("job_description_text")
    resume_files = request.files.getlist("resumes")

    if not job_description_text or not resume_files:
        return jsonify({"error": "Missing job description or resumes."}), 400

    all_results = []

    for resume_file in resume_files:
        if not resume_file.filename:
            continue

        resume_path = os.path.join(
            app.config["UPLOAD_FOLDER"],
            f"{uuid.uuid4()}_{resume_file.filename}",
        )
        resume_file.save(resume_path)

        try:
            resume_text = parse_pdf_from_path(resume_path)

            thread_id = str(uuid.uuid4())
            config = {"configurable": {"thread_id": thread_id}}

            initial_state = {
                "job_description": job_description_text,
                "resume_content": resume_text,
                "thread_id": thread_id
            }

            final_state = recruitment_graph.invoke(initial_state, config) or {}

            screening_results = final_state.get("screening_results", {})
            candidate_name = screening_results.get("candidateName", "Unknown")
            candidate_email = screening_results.get("candidateEmail", "Unknown")
            match_score = screening_results.get("matchScore", 0)

            status = "Shortlisted" if match_score >= 70 else "Rejected"

            insert_candidate(
                candidate_name,
                candidate_email,
                match_score,
                status,
                thread_id
            )

            is_paused = "final_status" not in final_state

            all_results.append(
                {
                    "filename": resume_file.filename,
                    "thread_id": thread_id,
                    "is_paused": is_paused,
                    "state": final_state,
                    "screening_results": screening_results
                }
            )

        except Exception as e:
            all_results.append(
                {"filename": resume_file.filename, "error": str(e)}
            )

        finally:
            os.remove(resume_path)

    return jsonify(all_results)


@app.route("/resume", methods=["POST"])
def resume_workflow():
    if not session.get("logged_in"):
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json()
    thread_id = data.get("thread_id")
    decision = data.get("decision")

    if not thread_id or not decision:
        return jsonify({"error": "thread_id and decision required"}), 400

    config = {"configurable": {"thread_id": thread_id}}

    if decision == "approve":
        final_state = recruitment_graph.invoke(None, config)
        update_candidate_status(thread_id, "Email Sent")

    elif decision == "reject":
        state_values = recruitment_graph.get_state(config).values
        state_values["final_status"] = "Rejected by Recruiter"
        update_candidate_status(thread_id, "Rejected")
        return jsonify({"thread_id": thread_id, "is_paused": False, "state": state_values})

    elif decision == "manual_edit_and_send":
        edited_email_body = data.get("edited_email")
        current_state = recruitment_graph.get_state(config).values
        current_state["drafted_email"]["body"] = edited_email_body
        recruitment_graph.update_state(config, current_state)

        final_state = recruitment_graph.invoke(None, config)
        update_candidate_status(thread_id, "Email Sent")

    else:
        return jsonify({"error": "Invalid decision"}), 400

    return jsonify({
        "thread_id": thread_id,
        "is_paused": False,
        "state": final_state
    })


if __name__ == "__main__":
    app.run(port=5001, debug=True)
