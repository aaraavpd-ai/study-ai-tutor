import csv
import io
import json
import os
import time
from datetime import date, datetime
import streamlit as st
from google import genai
from google.genai import types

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

@st.cache_data(show_spinner=False)
def build_pdf_bytes(title: str, main_body: str, answer_key: str = "") -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.multi_cell(pdf.epw, 9, clean_for_pdf(title), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 11)
    for line in main_body.splitlines():
        if line.strip():
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(pdf.epw, 6, clean_for_pdf(line), new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.ln(4)
    if answer_key.strip():
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 14)
        pdf.multi_cell(pdf.epw, 9, "Answer Key / Marking Scheme", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
        pdf.set_font("Helvetica", "", 11)
        for line in answer_key.splitlines():
            if line.strip():
                pdf.set_x(pdf.l_margin)
                pdf.multi_cell(pdf.epw, 6, clean_for_pdf(line), new_x="LMARGIN", new_y="NEXT")
            else:
                pdf.ln(4)
    out = pdf.output()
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

if "last_restored_file" not in st.session_state:
    st.session_state.last_restored_file = None

# --- Helper to Load API Key Quietly from Secrets ---
def get_api_key():
    try:
        key = st.secrets.get("GEMINI_API_KEY")
        return key.strip() if key else None
    except Exception:
        return None

# --- Helper to Render AI Message ---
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
            try:
                pdf_bytes = build_pdf_bytes(f"Study AI Tutor (by {DEVELOPER_NAME}) - Practice Sheet", main_body, answer_key)
                st.download_button(
                    label="📄 Download PDF",
                    data=pdf_bytes,
                    file_name=f"study_ai_{msg_index}.pdf",
                    mime="application/pdf",
                    key=f"dl_pdf_{msg_index}",
                    use_container_width=True,
                )
            except Exception:
                st.caption("PDF export skipped for this reply — use .txt instead.")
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
        "Number of questions (per selected type)",
        min_value=1,
        max_value=50,
        value=5,
        step=1,
        help="Type any number from 1 to 50.",
    )

    total_marks = st.number_input(
        "Total marks",
        min_value=5,
        max_value=200,
        value=20,
        step=5,
        help="Used to scale marks for Short Answers, Long Answers, and Test Papers.",
    )

    st.divider()
    st.subheader("⏱️ Exam Timer")
    timer_minutes = st.selectbox("Duration (minutes)", [15, 30, 45, 60], index=1)
    tcol1, tcol2 = st.columns(2)
    if tcol1.button("▶️ Start Timer", use_container_width=True):
        st.session_state.exam_end_ts = time.time() + (timer_minutes * 60)
        st.rerun()
    if tcol2.button("⏹️ Reset", use_container_width=True):
        st.session_state.exam_end_ts = None
        st.rerun()

    if st.session_state.exam_end_ts:
        remaining_sec = int(st.session_state.exam_end_ts - time.time())
        if remaining_sec > 0:
            mins, secs = divmod(remaining_sec, 60)
            st.info(f"⏳ Time left: **{mins:02d}:{secs:02d}**")
            if st.button("🔄 Refresh Time", use_container_width=True):
                st.rerun()
        else:
            st.warning("⏰ Time's up! Review your answers.")

    st.divider()
    st.subheader("📷 Add Multiple Photos / PDFs")

    uploaded_files = st.file_uploader(
        "Upload photos or PDFs",
        type=["jpg", "jpeg", "png", "pdf"],
        accept_multiple_files=True,
    )

    with st.expander("📸 Take Multiple Camera Photos"):
        cam_photo = st.camera_input(
            "Snap a page",
            key=f"cam_{st.session_state.camera_counter}",
        )
        if cam_photo is not None:
            if st.button("➕ Add This Photo", use_container_width=True):
                st.session_state.camera_photos.append({
                    "bytes": cam_photo.getvalue(),
                    "mime": cam_photo.type or "image/jpeg",
                    "name": f"Camera Photo {len(st.session_state.camera_photos) + 1}",
                })
                st.session_state.camera_counter += 1
                st.rerun()

    total_attached = len(st.session_state.camera_photos) + (len(uploaded_files) if uploaded_files else 0)
    if total_attached > 0:
        st.caption(f"📎 **{total_attached} file(s) attached**")
        if st.session_state.camera_photos:
            for p in st.session_state.camera_photos:
                st.image(p["bytes"], caption=p["name"], width=140)
            if st.button("🧹 Clear Camera Photos", use_container_width=True):
                st.session_state.camera_photos = []
                st.rerun()
        if uploaded_files:
            for f in uploaded_files:
                if f.type == "application/pdf":
                    st.info(f"📄 {f.name}")
                else:
                    st.image(f, caption=f.name, width=140)

    st.divider()
    st.subheader("💾 Save & Restore Progress")
    st.metric("Questions Practiced Today", st.session_state.questions_practiced)
    st.caption("Save a backup file before closing so your marks and chats never get wiped when the website sleeps.")
    backup_bytes = build_progress_backup_bytes(
        st.session_state.marks_log,
        st.session_state.questions_practiced,
        st.session_state.messages,
    )
    st.download_button(
        label="💾 Download Full Backup (.json)",
        data=backup_bytes,
        file_name=f"study_ai_backup_{datetime.now().strftime('%Y%m%d')}.json",
        mime="application/json",
        use_container_width=True,
    )
    restore_file = st.file_uploader(
        "Restore from backup (.json)",
        type=["json"],
        key="restore_json_uploader",
    )
    if restore_file is not None:
        file_id = f"{restore_file.name}_{restore_file.size}"
        if st.session_state.last_restored_file != file_id:
            try:
                loaded = json.loads(restore_file.getvalue().decode("utf-8"))
                if isinstance(loaded.get("marks_log"), list):
                    st.session_state.marks_log = loaded["marks_log"]
                    save_marks(st.session_state.marks_log)
                if isinstance(loaded.get("questions_practiced"), int):
                    st.session_state.questions_practiced = loaded["questions_practiced"]
                if isinstance(loaded.get("messages"), list):
                    st.session_state.messages = loaded["messages"]
                st.session_state.last_restored_file = file_id
                st.rerun()
            except Exception as e:
                st.error(f"Could not read backup file: {e}")
        else:
            st.success(
                f"✅ Restored {len(st.session_state.messages)} chat message(s) "
                f"and {len(st.session_state.marks_log)} mark(s)!"
            )

    if DONATION_URL.strip():
        st.divider()
        st.subheader("☕ Support Study AI")
        st.caption("This app is completely free with no limits. If it helped you revise, consider leaving a tip via UPI!")
        st.link_button("☕ Support on Sygil (UPI)", DONATION_URL.strip(), use_container_width=True)

    st.divider()
    if st.button("🗑️ Clear Chat", use_container_width=True):
        st.session_state.messages = []
        st.rerun()
    st.caption(f"Made with ❤️ by **{DEVELOPER_NAME}**")

# --- Main Tabs ---
tab_chat, tab_marks = st.tabs(["💬 Study Chat", "📊 Marks"])

# ==================== TAB 1: STUDY CHAT ====================
with tab_chat:
    st.caption("Quick actions:")
    qcol1, qcol2, qcol3 = st.columns(3)
    if qcol1.button("📝 Quiz me on my notes", use_container_width=True):
        st.session_state.pending_prompt = f"Make {num_questions} questions for each selected mode (total {total_marks} marks){f' on {topic.strip()}' if topic.strip() else ''} based on my attached notes/photos."
    if qcol2.button("💡 Explain simply", use_container_width=True):
        st.session_state.pending_prompt = f"Explain {topic.strip() if topic.strip() else 'this topic'} step-by-step in simple language with an everyday example."
    if qcol3.button("📋 Create a practice test", use_container_width=True):
        st.session_state.pending_prompt = f"Create a {total_marks}-mark practice test with {num_questions} questions per selected mode{f' on {topic.strip()}' if topic.strip() else ''} based on my notes."

    for idx, msg in enumerate(st.session_state.messages):
        with st.chat_message(msg["role"]):
            if msg.get("images"):
                cols = st.columns(min(len(msg["images"]), 3))
                for i, img_bytes in enumerate(msg["images"]):
                    cols[i % len(cols)].image(img_bytes, width=180)
            if msg.get("pdf_names"):
                for pname in msg["pdf_names"]:
                    st.caption(f"📄 Attached PDF: {pname}")

            if msg["role"] == "assistant":
                render_assistant_message(msg["content"], idx)
            else:
                st.markdown(msg["content"])

# ==================== TAB 2: MARKS ====================
with tab_marks:
    st.subheader("📊 Track Your Marks")
    st.write("Log your quiz and test scores. Use **Download Marks CSV** (or **Download Full Backup** in the sidebar) to keep them safe across visits.")

    with st.form("add_mark_form", clear_on_submit=True):
        mcol1, mcol2 = st.columns(2)
        with mcol1:
            mark_subject = st.selectbox(
                "Subject",
                ["Science", "Math", "English", "History / Social", "Geography", "French / Languages", "IT / Computer Science", "General"],
            )
            marks_scored = st.number_input("Marks scored", min_value=0.0, max_value=1000.0, value=18.0, step=0.5)
        with mcol2:
            mark_topic = st.text_input(
                "Test / Topic name",
                value=topic.strip(),
                placeholder="e.g., Unit 5 Reactivity Quiz",
            )
            log_total_marks = st.number_input("Total marks", min_value=1.0, max_value=1000.0, value=float(total_marks), step=1.0)

        submitted = st.form_submit_button("➕ Save Mark", use_container_width=True)
        if submitted:
            pct = round((marks_scored / log_total_marks) * 100, 1) if log_total_marks > 0 else 0.0
            st.session_state.marks_log.append({
                "Date": str(date.today()),
                "Subject": mark_subject,
                "Test / Topic": mark_topic.strip() or f"{mark_subject} Test",
                "Scored": marks_scored,
                "Out of": log_total_marks,
                "Percentage (%)": pct,
            })
            save_marks(st.session_state.marks_log)
            st.success(f"Saved! {marks_scored}/{log_total_marks} ({pct}%)")

    with st.expander("⬆️ Restore Marks from a Saved CSV"):
        csv_upload = st.file_uploader("Upload a previously downloaded marks CSV", type=["csv"], key="marks_csv_uploader")
        if csv_upload is not None:
            if st.button("Load Marks from CSV", use_container_width=True):
                try:
                    reader = csv.DictReader(io.StringIO(csv_upload.getvalue().decode("utf-8")))
                    restored = []
                    for row in reader:
                        restored.append({
                            "Date": row.get("Date", str(date.today())),
                            "Subject": row.get("Subject", "General"),
                            "Test / Topic": row.get("Test / Topic", "Test"),
                            "Scored": float(row.get("Scored", 0)),
                            "Out of": float(row.get("Out of", 100)),
                            "Percentage (%)": float(row.get("Percentage (%)", 0)),
                        })
                    st.session_state.marks_log = restored
                    save_marks(st.session_state.marks_log)
                    st.success(f"Restored {len(restored)} mark(s)!")
                    st.rerun()
                except Exception as e:
                    st.error(f"Could not read CSV file: {e}")

    if st.session_state.marks_log:
        percentages = [entry["Percentage (%)"] for entry in st.session_state.marks_log]
        scol1, scol2, scol3 = st.columns(3)
        scol1.metric("Tests Logged", len(percentages))
        scol2.metric("Average Score", f"{round(sum(percentages) / len(percentages), 1)}%")
        scol3.metric("Best Score", f"{max(percentages)}%")

        weakest = min(st.session_state.marks_log, key=lambda x: x["Percentage (%)"])
        st.warning(
            f"🎯 **Weakest topic so far:** {weakest['Subject']} — **{weakest['Test / Topic']}** "
            f"({weakest['Percentage (%)']}%)"
        )
        if st.button("📝 Revise this topic in Study Chat", use_container_width=True):
            st.session_state.pending_prompt = (
                f"I scored {weakest['Percentage (%)']}% on {weakest['Test / Topic']} in {weakest['Subject']}. "
                f"Please explain the key concepts simply and give me {num_questions} practice questions to improve."
            )
            st.success("Sent to Study Chat! Click the 💬 Study Chat tab to view your revision.")

        st.bar_chart(
            {entry["Test / Topic"]: entry["Percentage (%)"] for entry in st.session_state.marks_log}
        )
        st.dataframe(st.session_state.marks_log, use_container_width=True)

        mact1, mact2 = st.columns(2)
        with mact1:
            st.download_button(
                label="⬇️ Download Marks CSV",
                data=marks_to_csv_bytes(st.session_state.marks_log),
                file_name=f"study_ai_marks_{datetime.now().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with mact2:
            if st.button("🗑️ Clear All Marks", use_container_width=True):
                st.session_state.marks_log = []
                save_marks(st.session_state.marks_log)
                st.rerun()
    else:
        st.info("No marks logged yet. Add your first quiz or test score above!")

# --- Chat Input ---
typed_prompt = st.chat_input("Type notes, ask a doubt, or press Enter after attaching photos/PDFs...")
user_prompt = typed_prompt or st.session_state.pending_prompt
if st.session_state.pending_prompt:
    st.session_state.pending_prompt = None

if user_prompt:
    api_key = get_api_key()
    if not api_key:
        st.error(
            "App API key is not configured yet. Create `.streamlit/secrets.toml` with "
            '`GEMINI_API_KEY = "your-key"` (or add it under Settings → Secrets on Streamlit Cloud).'
        )
    elif not selected_modes:
        st.warning("Please select at least one study mode in the left sidebar.")
    else:
        attached_parts = []
        display_images = []
        display_pdfs = []

        for p in st.session_state.camera_photos:
            attached_parts.append(types.Part.from_bytes(data=p["bytes"], mime_type=p["mime"]))
            display_images.append(p["bytes"])

        if uploaded_files:
            for f in uploaded_files:
                f_bytes = f.getvalue()
                f_mime = f.type or "application/octet-stream"
                attached_parts.append(types.Part.from_bytes(data=f_bytes, mime_type=f_mime))
                if f_mime == "application/pdf":
                    display_pdfs.append(f.name)
                else:
                    display_images.append(f_bytes)

        modes_label = " + ".join(selected_modes)
        topic_tag = f" • {topic.strip()}" if topic.strip() else ""
        user_display = f"**[{modes_label} • {grade} {subject}{topic_tag} • {total_marks} Marks]** {user_prompt}"

        st.session_state.messages.append({
            "role": "user",
            "content": user_display,
            "images": display_images,
            "pdf_names": display_pdfs,
        })

        with tab_chat:
            with st.chat_message("user"):
                if display_images:
                    cols = st.columns(min(len(display_images), 3))
                    for i, img_bytes in enumerate(display_images):
                        cols[i % len(cols)].image(img_bytes, width=180)
                for pname in display_pdfs:
                    st.caption(f"📄 Attached PDF: {pname}")
                st.markdown(user_display)

        combined_mode_instructions = "\n".join(
            [f"- **{m}**: {MODE_PROMPTS[m]}" for m in selected_modes]
        )
        needs_answer_key = any(m in QUESTION_MODES for m in selected_modes)
        answer_key_rule = (
            "IMPORTANT: Put ALL answers, marking schemes, hints, flashcards back-sides, and explanations together AFTER this exact divider on its own line:\n"
            "---ANSWER_KEY---"
            if needs_answer_key
            else ""
        )

        topic_instruction = f"Specific Topic / Chapter: {topic.strip()}.\n" if topic.strip() else ""
        system_instruction = (
            f"You are a helpful, friendly study tutor for a {grade} student studying {subject}.\n"
            f"{topic_instruction}"
            f"Difficulty level: {difficulty}.\n"
            f"Target Total Marks for the test/questions: {total_marks} marks.\n"
            f"The student selected these study mode(s):\n{combined_mode_instructions}\n\n"
            f"Create a clear, separate section heading for each selected mode.\n"
            f"For any question-generating mode ({', '.join(QUESTION_MODES)}), generate EXACTLY {num_questions} items for that mode unless the user asks for a different count.\n"
            f"Assign marks cleanly so that Short Answers are 2 or 3 marks each, Long Answers are 3, 4, or 5 marks each, and the overall paper/questions scale appropriately to {total_marks} total marks.\n"
            f"{answer_key_rule}"
        )

        contents = []
        for m in st.session_state.messages[-6:-1]:
            role_label = "Student" if m["role"] == "user" else "Tutor"
            contents.append(f"{role_label}: {m['content']}")

        contents.append(f"Student: {user_prompt}")
        contents.extend(attached_parts)

        with tab_chat:
            with st.chat_message("assistant"):
                with st.spinner("Thinking..."):
                    reply = None
                    last_error = None

                    for model_name in MODELS_TO_TRY:
                        for attempt in range(2):
                            try:
                                client = genai.Client(api_key=api_key)
                                response = client.models.generate_content(
                                    model=model_name,
                                    contents=contents,
                                    config=types.GenerateContentConfig(
                                        system_instruction=system_instruction
                                    ),
                                )
                                reply = response.text
                                break
                            except Exception as e:
                                last_error = e
                                err_text = str(e)
                                if "503" in err_text or "UNAVAILABLE" in err_text:
                                    time.sleep(2)
                                    continue
                                break
                        if reply is not None:
                            break

                    if reply is not None:
                        msg_idx = len(st.session_state.messages)
                        st.session_state.messages.append({
                            "role": "assistant",
                            "content": reply,
                        })

                        q_modes_selected = sum(
                            1 for m in selected_modes if m in QUESTION_MODES
                        )
                        if q_modes_selected > 0:
                            st.session_state.questions_practiced += int(num_questions) * q_modes_selected

                        render_assistant_message(reply, msg_idx)
                    else:
                        st.error(f"All models are busy right now. Please try again in a minute. Details: {last_error}")

# --- Subtle Developer Credit & Donation Banner at the Bottom ---
st.divider()
st.caption(f"Study AI Tutor • Developed by **{DEVELOPER_NAME}**")
if DONATION_URL.strip():
    st.link_button("☕ Enjoying Study AI? Support the developer on Sygil (UPI)!", DONATION_URL.strip())
