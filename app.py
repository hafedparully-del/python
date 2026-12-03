import os
from flask import Flask, render_template, request, jsonify
from dotenv import load_dotenv
from google import genai
from google.genai import types
from db import get_db_connection, init_db

# Muat variabel dari file .env
load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "nusa-ai-default-key")

# Inisialisasi database saat aplikasi dijalankan
init_db()

# Konfigurasi Gemini Client
API_KEY = os.getenv("GEMINI_API_KEY")
client = genai.Client(api_key=API_KEY) if API_KEY else None

SYSTEM_INSTRUCTION = (
    "Kamu adalah Nusa AI, asisten virtual cerdas yang ramah, lugas, dan solutif. "
    "Jawablah pertanyaan pengguna dengan bahasa Indonesia yang natural, terstruktur, "
    "dan mudah dipahami, kecuali pengguna meminta bahasa lain."
)


@app.route("/")
def index():
    """Menampilkan halaman utama chatbot Nusa AI."""
    return render_template("index.html")


@app.route("/api/sessions", methods=["GET"])
def get_sessions():
    """Mengambil semua daftar sesi percakapan dari SQLite."""
    conn = get_db_connection()
    sessions = conn.execute(
        "SELECT id, title, created_at FROM sessions ORDER BY id DESC"
    ).fetchall()
    conn.close()
    return jsonify([dict(row) for row in sessions])


@app.route("/api/sessions", methods=["POST"])
def create_session():
    """Membuat sesi percakapan baru."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO sessions (title) VALUES (?)", ("Obrolan Baru",))
    session_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return jsonify({"id": session_id, "title": "Obrolan Baru"}), 201


@app.route("/api/sessions/<int:session_id>", methods=["DELETE"])
def delete_session(session_id):
    """Menghapus sesi percakapan beserta seluruh pesannya."""
    conn = get_db_connection()
    conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.commit()
    conn.close()
    return jsonify({"status": "deleted"})


@app.route("/api/sessions/<int:session_id>/messages", methods=["GET"])
def get_messages(session_id):
    """Mengambil riwayat pesan pada sesi tertentu."""
    conn = get_db_connection()
    messages = conn.execute(
        "SELECT id, role, content, created_at FROM messages WHERE session_id = ? ORDER BY id ASC",
        (session_id,),
    ).fetchall()
    conn.close()
    return jsonify([dict(row) for row in messages])


@app.route("/api/chat", methods=["POST"])
def chat():
    """Memproses pesan pengguna, menyimpannya ke SQLite, dan meminta balasan Gemini Flash."""
    if not client:
        return jsonify({
            "error": "GEMINI_API_KEY belum diatur pada file .env."
        }), 500

    data = request.get_json()
    user_message = (data.get("message") or "").strip()
    session_id = data.get("session_id")

    if not user_message:
        return jsonify({"error": "Pesan tidak boleh kosong."}), 400

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # Buat sesi baru otomatis jika belum ada session_id
        if not session_id:
            initial_title = (
                user_message[:40] + "..." if len(user_message) > 40 else user_message
            )
            cursor.execute("INSERT INTO sessions (title) VALUES (?)", (initial_title,))
            session_id = cursor.lastrowid
        else:
            # Perbarui judul sesi jika masih bernama default "Obrolan Baru"
            session = cursor.execute(
                "SELECT title FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if session and session["title"] == "Obrolan Baru":
                new_title = (
                    user_message[:40] + "..." if len(user_message) > 40 else user_message
                )
                cursor.execute(
                    "UPDATE sessions SET title = ? WHERE id = ?", (new_title, session_id)
                )

        # Simpan pesan pengguna ke database
        cursor.execute(
            "INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)",
            (session_id, "user", user_message),
        )
        conn.commit()

        # Ambil seluruh riwayat pesan pada sesi ini agar AI memiliki konteks obrolan
        rows = cursor.execute(
            "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        ).fetchall()

        history_contents = [
            types.Content(
                role=row["role"],
                parts=[types.Part.from_text(text=row["content"])],
            )
            for row in rows
        ]

        # Panggil model Gemini Flash
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=history_contents,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                temperature=0.7,
            ),
        )

        ai_reply = response.text or "Maaf, tidak ada respons yang dihasilkan."

        # Simpan balasan AI ke database
        cursor.execute(
            "INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)",
            (session_id, "model", ai_reply),
        )
        conn.commit()

        updated_session = cursor.execute(
            "SELECT title FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()

        return jsonify({
            "session_id": session_id,
            "title": updated_session["title"] if updated_session else "Obrolan Baru",
            "reply": ai_reply,
        })

    except Exception as e:
        conn.rollback()
        return jsonify({"error": f"Terjadi kesalahan pada server/API: {str(e)}"}), 500
    finally:
        conn.close()


if __name__ == "__main__":
    app.run(debug=True, port=5000)