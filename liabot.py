import os
import json
import threading
from flask import Flask
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters, ContextTypes
from google import genai
from supabase import create_client

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
ALLOWED_USER = os.environ.get("TELEGRAM_USER", "").lstrip("@").lower().strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()

ai_client = genai.Client(api_key=GEMINI_API_KEY)
db = create_client(SUPABASE_URL, SUPABASE_KEY)

web_app = Flask(__name__)

@web_app.route("/")
def health():
    return "Lia Personal è attiva e online.", 200

def autorizzato(update: Update) -> bool:
    user = update.effective_user
    if not user:
        return False
    return str(user.id) == ALLOWED_USER or (user.username and user.username.lower() == ALLOWED_USER)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizzato(update):
        return
    await update.message.reply_text(
        "Ciao! Sono Lia Personal. Sono online nel cloud e collegata a Supabase.\n"
        "Scrivimi qualsiasi cosa o usa /stato per controllare la memoria."
    )

async def stato(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizzato(update):
        return
    res = db.table("lia_memoria").select("id", count="exact").execute()
    await update.message.reply_text(f"Connessione OK. Elementi attuali in memoria: {res.count}")

async def gestisci_messaggio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizzato(update):
        return
    testo = update.message.text

    memorie = db.table("lia_memoria").select("categoria, titolo, dati").order("id", desc=True).limit(10).execute().data
    regole = db.table("lia_regole_audit").select("tipo, contenuto").order("id", desc=True).limit(10).execute().data

    prompt = f"""Sei Lia Personal, l'assistente personale su misura dell'utente.
Regole e preferenze attive: {json.dumps(regole, ensure_ascii=False)}
Ultime memorie nel database: {json.dumps(memorie, ensure_ascii=False)}

Messaggio utente: "{testo}"

Se l'utente ti chiede di salvare, ricordare, annotare qualcosa o creare una nuova categoria/struttura dati,
rispondi in modo naturale e aggiungi in fondo al messaggio ESATTAMENTE questo blocco JSON (verrà salvato nel database e nascosto all'utente):
<SALVA_DB>{{"categoria": "nome_categoria", "titolo": "titolo_breve", "dati": {{"contenuto": "..."}}}}</SALVA_DB>
Altrimenti rispondi normalmente in italiano chiaro e conciso."""

    risposta_ai = ai_client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt
    ).text

    if "<SALVA_DB>" in risposta_ai and "</SALVA_DB>" in risposta_ai:
        parte_visibile, resto = risposta_ai.split("<SALVA_DB>", 1)
        json_str = resto.split("</SALVA_DB>", 1)[0].strip()
        try:
            record = json.loads(json_str)
            db.table("lia_memoria").insert(record).execute()
            risposta_finale = parte_visibile.strip() + f"\n\n_(Salvato in memoria sotto: {record.get('categoria')})_"
        except Exception as e:
            risposta_finale = parte_visibile.strip() + f"\n\n_(Errore salvataggio DB: {e})_"
    else:
        risposta_finale = risposta_ai

    await update.message.reply_text(risposta_finale)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    threading.Thread(target=lambda: web_app.run(host="0.0.0.0", port=port), daemon=True).start()
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stato", stato))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, gestisci_messaggio))
    print("Lia avviata con successo!")
    app.run_polling()
