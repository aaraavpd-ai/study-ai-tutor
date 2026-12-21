import csv
import io
import json
import os
import time
from datetime import date, datetime
import streamlit as st
from google import genai
from google.genai import types

# Optional PDF generation via fpdf2 (gracefully skipped if not installed yet)
try:
    from fpdf import FPDF
    HAS_FPDF = True
except ImportError:
    HAS_FPDF = False

st.set_page_config(
    page_title="Study AI Tutor",
    page_icon="📚",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# --- Configuration ---
DONATION_URL = "https://www.sygil.app/aaraavpd22"
DEVELOPER_NAME = "Aaraav"
MODELS_TO_TRY = ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"]
MARKS_FILE = "marks.json"

st.title("📚 Study AI Tutor")
st.caption(f"✨ Developed by **{DEVELOPER_NAME}**")
st.write("Chat, upload multiple PDFs or textbook photos, combine quizzes/tests/flashcards/HOTS, and track your marks!")

# Mode-specific instructions for the AI
MODE_PROMPTS = {
    "Quiz (MCQs)": (
        "Create multiple-choice questions (MCQs) with 4 options (A, B, C, D). "
        "Put ALL correct answers and a 1-sentence explanation for each inside the Answer Key section."
    ),
    "Short Answers": (
        "Create concise short-answer questions where each question is worth 2 or 3 marks depending on the "
        "total marks of the test. Show the marks in brackets next to every question (e.g., [2 marks] or [3 marks]). "
        "Put key answer points and marking criteria inside the Answer Key section."
    ),
    "Long Answers": (
        "Create detailed long-answer questions where each question is worth 3, 4, or 5 marks depending on the "
        "total marks of the test. Show the marks in brackets next to every question (e.g., [3 marks], [4 marks], or [5 marks]). "
        "Put structured model answers and marking points inside the Answer Key section."
    ),
    "Test Paper": (
        "Write a structured practice test with a mix of 1-mark short questions, 2-mark explain questions, "
        "and 3- to 5-mark long/application questions. Show marks for each question so they add up to the requested total marks. "
        "Put a brief marking scheme inside the Answer Key section."
    ),
    "HOTS (Higher Order Thinking)": (
        "Create Higher Order Thinking Skills (HOTS) questions focusing on 'why', 'what if', "
        "real-world application, comparison, and problem-solving. "
        "Put short hints and model answer points inside the Answer Key section."
    ),
    "Flashcards": (
        "Create revision flashcards. Under the main section, list ONLY the numbered front side "
        "(key term, formula, or short prompt). Put the matching numbered back side "
        "(concise definition, answer, or memory tip) inside the Answer Key section."
    ),
    "Doubt Clarification": (
        "Clear up the student's doubts using simple, step-by-step language, an easy everyday example, "
        "and a quick summary takeaway."
    ),
    "Check My Answer": (
        "Act as a strict but encouraging grader. Check the student's answer from their text and/or attached photos. "
        "Clearly state: 1) What is correct, 2) Any mistakes or missing keywords, 3) A suggested score/grade, "
        "and 4) How to write the ideal answer."
    ),
}

QUESTION_MODES = [
    "Quiz (MCQs)",
    "Short Answers",
    "Long Answers",
    "Test Paper",
    "HOTS (Higher Order Thinking)",
    "Flashcards",
]

# --- Helpers for Persistent Marks & Backups ---
def load_marks():
    if os.path.exists(MARKS_FILE):
        try:
            with open(MARKS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception:
            return []
    return []

def save_marks(marks_list):
    try:
        with open(MARKS_FILE, "w", encoding="utf-8") as f:
            json.dump(marks_list, f, indent=2)
    except Exception:
        pass

def marks_to_csv_bytes(marks_list):
    output = io.StringIO()
    if marks_list:
        writer = csv.DictWriter(output, fieldnames=list(marks_list[0].keys()))
        writer.writeheader()
        writer.writerows(marks_list)
    return output.getvalue().encode("utf-8")

def build_progress_backup_bytes(marks_list, questions_practiced, messages):
    # Strip raw binary images from chat backup so the file stays lightweight & JSON-safe
    clean_messages = [
        {"role": m["role"], "content": m["content"]}
        for m in messages
        if isinstance(m, dict) and "role" in m and "content" in m
    ]
    payload = {
        "saved_at": datetime.now().isoformat(),
        "usage_date": str(date.today()),
        "questions_practiced": int(questions_practiced),
        "marks_log": marks_list,
        "messages": clean_messages,
    }
    return json.dumps(payload, indent=2).encode("utf-8")

# --- Helper for Printable PDF Generation ---
def clean_for_pdf(text: str) -> str:
    return (
        text.replace("’", "'")
        .replace("‘", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("–", "-")
        .replace("—", "-")
        .replace("•", "*")
        .encode("latin-1", "replace")
        .decode("latin-1")
    )

def build_pdf_bytes(title: str, main_body: str, answer_key: str = "") -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.multi_cell(0, 9, clean_for_pdf(title))
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 11)
    for line in main_body.splitlines():
        pdf.multi_cell(0, 6, clean_for_pdf(line))
    if answer_key.strip():
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 14)
        pdf.multi_cell(0, 9, "Answer Key / Marking Scheme")
        pdf.ln(3)
        pdf.set_font("Helvetica", "", 11)
        for line in answer_key.splitlines():
            pdf.multi_cell(0, 6, clean_for_pdf(line))
    out = pdf.output(dest="S")
    return bytes(out) if isinstance(out, (bytes, bytearray)) else out.encode("latin-1")

# --- Session State Initialization ---
today_str = str(date.today())
if "usage_date" not in st.session_state or st.session_state.usage_date != today_str:
    st.session_state.usage_date = today_str
    st.session_state.questions_practiced = 0

if "messages" not in st.session_state:
    st.session_state.messages = []

if "camera_photos" not in st.session_state:
    st.session_state.camera_photos = []

if "camera_counter" not in st.session_state:
    st.session_state.camera_counter = 0

if "pending_prompt" not in st.session_state:
    st.session_state.pending_prompt = None

if "marks_log" not in st.session_state:
    st.session_state.marks_log = load_marks()

if "exam_end_ts" not in st.session_state:
    st.session_state.exam_end_ts = None

# --- Helper to Load API Key Quietly from Secrets ---
def get_api_key():
    try:
        key = st.secrets.get("GEMINI_API_KEY")
        return key.strip() if key else None
    except Exception:
        return None

# --- Helper to Render AI Message with Hidden Answer Key, PDF/TXT Downloads & Follow-Up Buttons ---
def render_assistant_message(content: str, msg_index: int):
    if "---ANSWER_KEY---" in content:
        parts = content.split("---ANSWER_KEY---", 1)
        main_body = parts[0].strip()
        answer_key = parts[1].strip()
        st.markdown(main_body)
        with st.expander("👀 Reveal Answer Key"):
            st.markdown(answer_key)
        download_text = f"{main_body}\n\n--- ANSWER KEY ---\n{answer_key}"
    else:
        main_body = content
        answer_key = ""
        st.markdown(content)
        download_text = content

    dcol1, dcol2 = st.columns(2)
    with dcol1:
        st.download_button(
            label="⬇️ Download .txt",
            data=download_text,
            file_name=f"study_ai_{msg_index}.txt",
            mime="text/plain",
            key=f"dl_txt_{msg_index}",
            use_container_width=True,
        )
    with dcol2:
        if HAS_FPDF:
            pdf_bytes = build_pdf_bytes(f"Study AI Tutor (by {DEVELOPER_NAME}) - Practice Sheet", main_body, answer_key)
            st.download_button(
                label="📄 Download PDF",
                data=pdf_bytes,
                file_name=f"study_ai_{msg_index}.pdf",
                mime="application/pdf",
                key=f"dl_pdf_{msg_index}",
                use_container_width=True,
            )
        else:
            st.caption("Install `fpdf2` for PDF export.")

    fcol1, fcol2 = st.columns(2)
    if fcol1.button("🔍 Simplify further", key=f"simp_{msg_index}", use_container_width=True):
        st.session_state.pending_prompt = "Simplify that last explanation even more using very easy words and a short everyday analogy."
        st.rerun()
    if fcol2.button("🔥 Harder example", key=f"hard_{msg_index}", use_container_width=True):
        st.session_state.pending_prompt = "Give me a harder, exam-level example or question on that same topic with a step-by-step solution."
        st.rerun()

# --- Sidebar Controls ---
with st.sidebar:
    st.header("⚙️ Settings")

    selected_modes = st.multiselect(
        "Choose study mode(s):",
        list(MODE_PROMPTS.keys()),
        default=["Quiz (MCQs)"],
        help="You can select one or combine multiple question types at once!",
    )

    col1, col2 = st.columns(2)
    with col1:
        grade = st.selectbox(
            "Grade",
            ["Grade 6", "Grade 7", "Grade 8", "Grade 9", "Grade 10", "Grade 11", "Grade 12", "College"],
            index=2,
        )
    with col2:
        subject = st.selectbox(
            "Subject",
            ["General", "Science", "Math", "English", "History / Social", "Geography", "French / Languages", "IT / Computer Science"],
            index=1,
        )

    topic = st.text_input(
        "📌 Topic (optional)",
        placeholder="e.g., Sound Waves, Reactivity Series",
        help="Focuses the AI on this specific chapter or topic and pre-fills the Marks tab.",
    )

    difficulty = st.selectbox("Difficulty", ["Easy", "Medium", "Exam Level"], index=1)

    num_questions = st.number_input(
        "Number of questions (per
