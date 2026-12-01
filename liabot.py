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
        "• Scrivimi qualsiasi cosa\n"
        "• Mandami un file .json o .txt (es. export di Alessia Mind/OS) per importarlo in memoria\n"
        "• Usa /stato per controllare il database"
    )

async def stato(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizzato(update):
        return
    res = db.table("lia_memoria").select("id", count="exact").execute()
    await update.message.reply_text(f"Connessione OK. Elementi attuali in memoria: {res.count}")

async def gestisci_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizzato(update):
        return
    doc = update.message.document
    nome_file = doc.file_name.lower()
    await update.message.reply_text(f"Ricevuto '{doc.file_name}'. Analizzo e salvo su Supabase...")

    file_tg = await doc.get_file()
    contenuto_bytes = await file_tg.download_as_bytearray()
    testo_file = contenuto_bytes.decode("utf-8", errors="ignore")

    # Se è già un JSON valido con lista di record
    try:
        dati_json = json.loads(testo_file)
        if isinstance(dati_json, list):
            for item in dati_json:
                record = {
                    "categoria": item.get("categoria", "import_chatgpt"),
                    "titolo": item.get("titolo", doc.file_name),
                    "dati": item.get("dati", item),
                    "collegamenti": item.get("collegamenti", [])
                }
                db.table("lia_memoria").insert(record).execute()
            await update.message.reply_text(f"Migrazione completata! Salvati {len(dati_json)} elementi in memoria.")
            return
    except Exception:
        pass

    # Altrimenti usa Gemini per strutturare il testo/export e salvarlo
    prompt = f"""Analizza questo export proveniente da '{doc.file_name}' (sistema Alessia Mind / Alessia OS).
Estrai tutti gli elementi distinti (regole, note, bolle, task, moduli) e restituisci SOLO un array JSON valido con questa struttura:
[{{"categoria": "mind_o_os", "titolo": "Titolo sintetico", "dati": {{"contenuto": "dettaglio completo"}}, "collegamenti": []}}]

Contenuto da elaborare:
{testo_file[:25000]}"""

    risposta = ai_client.models.generate_content(model="gemini-2.5-flash", contents=prompt).text
    pulito = risposta.replace("```json", "").replace("```", "").strip()
    try:
        lista_record = json.loads(pulito)
        for record in lista_record:
            db.table("lia_memoria").insert(record).execute()
        await update.message.reply_text(f"Importazione intelligente completata! Estratti e salvati {len(lista_record)} elementi su Supabase.")
    except Exception as e:
        # Fallback: salva comunque l'intero contenuto grezzo per non perdere nulla
        db.table("lia_memoria").insert({
            "categoria": "import_grezzo",
            "titolo": doc.file_name,
            "dati": {"testo": testo_file}
        }).execute()
        await update.message.reply_text(f"File salvato in blocco unico in memoria (parsing parziale: {e}).")

async def gestisci_messaggio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizzato(update):
        return
    testo = update.message.text

    memorie = db.table("lia_memoria").select("categoria, titolo, dati").order("id", desc=True).limit(15).execute().data
    regole = db.table("lia_regole_audit").select("tipo, contenuto").order("id", desc=True).limit(10).execute().data

    prompt = f"""Sei Lia Personal, l'assistente personale su misura dell'utente.
Regole e preferenze attive: {json.dumps(regole, ensure_ascii=False)}
Memorie recenti nel database (include Alessia Mind e Alessia OS): {json.dumps(memorie, ensure_ascii=False)}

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
    app.add_handler(MessageHandler(filters.Document.ALL, gestisci_file))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, gestisci_messaggio))
    print("Lia avviata con supporto migrazione file!")
    app.run_polling()
