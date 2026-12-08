# Rag_Test_GPT

A local Retrieval-Augmented Generation (RAG) chatbot built with Flask, PyPDF, SentenceTransformers (`all-MiniLM-L6-v2`), FAISS, and Ollama (`qwen2.5:3b`).

## Features

- **Multi-PDF ingestion & persistence**: Extracts text page-by-page (`500`-char chunks with `100`-char overlap), tracks upload progress (`/upload-progress`), syncs existing PDFs in `uploads/` on startup, and persists the FAISS index and chunk metadata in `vector_store/`.
- **Document management**: View indexed PDFs with chunk counts (`GET /documents`), filter chat queries by a single PDF, and delete PDFs cleanly (`DELETE /documents/<filename>`).
- **Streaming hybrid RAG with grounding reconciliation**: Streams `[NOTES]` and `[GENERAL]` sections over Server-Sent Events (`/chat`), strips meta-disclaimers, verifies sentence grounding against retrieved chunk embeddings, deduplicates general knowledge, and attaches expandable page-level source citations.
- **Multi-turn context**: Includes recent conversation turns in `/chat` requests for follow-up questions.

## Prerequisites

- Python 3.10+
- [Ollama](https://ollama.com/) installed locally with the `qwen2.5:3b` model pulled:
  ```bash
  ollama pull qwen2.5:3b
  ```

## Setup & Run

1. Create and activate a virtual environment:
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```
2. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
3. Start Ollama (if not already running):
   ```powershell
   ollama serve
   ```
4. Start the Flask app:
   ```powershell
   python app.py
   ```
5. Open `http://127.0.0.1:5000` in your browser.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
