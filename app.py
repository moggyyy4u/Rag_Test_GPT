import json
import os
import re
import threading
import time
import numpy as np

start = time.perf_counter()
from flask import Flask, render_template, request, Response, stream_with_context
print("Flask:", round(time.perf_counter()-start, 2))

start = time.perf_counter()
print("JSON and OS:", round(time.perf_counter()-start, 2))

start = time.perf_counter()
from pypdf import PdfReader
print("PyPDF:", round(time.perf_counter()-start, 2))


start = time.perf_counter()
import faiss
print("FAISS:", round(time.perf_counter()-start, 2))

start = time.perf_counter()
import ollama
print("Ollama:", round(time.perf_counter()-start, 2))


app= Flask(__name__)

start_time= time.perf_counter()
embedding_model =None
def get_embedding_model():
    global embedding_model

    if embedding_model is None:
        from sentence_transformers import SentenceTransformer
        embedding_model=SentenceTransformer("all-MiniLM-L6-v2")
    return embedding_model

VECTOR_STORE_DIR = "vector_store"
FAISS_INDEX_PATH = os.path.join(VECTOR_STORE_DIR, "faiss.index")
CHUNKS_PATH = os.path.join(VECTOR_STORE_DIR, "chunks.json")

store_lock = threading.Lock()
faiss_index = None
chunks = []
uploaded_files = set()
upload_progress={
     "percent":0,
     "status":"idle"
}


def save_vector_store():
    """Persist the FAISS index and chunk metadata to disk, or clear files if empty."""
    if faiss_index is None or not chunks:
        for path in (FAISS_INDEX_PATH, CHUNKS_PATH):
            if os.path.exists(path):
                os.remove(path)
        return

    os.makedirs(VECTOR_STORE_DIR, exist_ok=True)
    tmp_index = FAISS_INDEX_PATH + ".tmp"
    tmp_chunks = CHUNKS_PATH + ".tmp"
    faiss.write_index(faiss_index, tmp_index)
    with open(tmp_chunks, "w", encoding="utf-8") as f:
        json.dump(chunks, f, ensure_ascii=False)
    os.replace(tmp_index, FAISS_INDEX_PATH)
    os.replace(tmp_chunks, CHUNKS_PATH)


def load_vector_store():
    """Load persisted FAISS index and chunk metadata from disk if present."""
    global faiss_index, chunks, uploaded_files
    if not (os.path.exists(FAISS_INDEX_PATH) and os.path.exists(CHUNKS_PATH)):
        return

    loaded_index = faiss.read_index(FAISS_INDEX_PATH)
    with open(CHUNKS_PATH, "r", encoding="utf-8") as f:
        loaded_chunks = json.load(f)

    if loaded_index.ntotal != len(loaded_chunks):
        print("Vector store mismatch detected; resetting in-memory state.")
        return

    faiss_index = loaded_index
    chunks = loaded_chunks
    uploaded_files = {chunk["filename"] for chunk in chunks}
    print(f"Loaded persisted vector store: {len(chunks)} chunks across {len(uploaded_files)} file(s).")


def list_indexed_documents():
    """Return sorted indexed filenames with their stored chunk counts."""
    counts = {}
    for chunk in chunks:
        name = chunk["filename"]
        counts[name] = counts.get(name, 0) + 1
    return [
        {"filename": name, "chunks": counts[name]}
        for name in sorted(counts)
    ]


def index_pdf_file(file_path, filename, track_progress=False):
    """Extract, chunk, embed, and persist a PDF file into the FAISS store."""
    global faiss_index, chunks, upload_progress

    if track_progress:
        upload_progress = {"percent": 20, "status": "Extracting PDF text..."}

    reader = PdfReader(file_path)
    new_chunks = []
    total_pages = len(reader.pages)
    chunk_size = 500
    overlap = 100

    for page_number, page in enumerate(reader.pages, start=1):
        if track_progress:
            upload_progress = {
                "percent": 20 + int((page_number / max(total_pages, 1)) * 20),
                "status": f"Extracting page {page_number} of {total_pages}..."
            }
        page_text = page.extract_text() or ""

        position = 0
        while position < len(page_text):
            chunk = page_text[position:position + chunk_size]
            if chunk.strip():
                new_chunks.append({
                    "text": chunk,
                    "page": page_number,
                    "filename": filename
                })
            position += chunk_size - overlap

    if not new_chunks:
        return None

    texts = [chunk["text"] for chunk in new_chunks]
    model = get_embedding_model()
    all_vectors = []
    batch_size = 32
    total_batches = (len(texts) + batch_size - 1) // batch_size

    for i in range(0, len(texts), batch_size):
        batch = texts[i:i + batch_size]
        batch_vectors = model.encode(batch, normalize_embeddings=True)
        all_vectors.extend(batch_vectors)

        if track_progress:
            completed_batches = (i // batch_size) + 1
            upload_progress = {
                "percent": 40 + int((completed_batches / total_batches) * 50),
                "status": f"Generating embeddings... {completed_batches}/{total_batches} batches"
            }

    vectors = np.asarray(all_vectors, dtype="float32")
    dimension = vectors.shape[1]

    if track_progress:
        upload_progress = {"percent": 90, "status": "Updating FAISS index..."}

    with store_lock:
        if filename in uploaded_files:
            raise ValueError("Duplicate filename")

        if faiss_index is None:
            faiss_index = faiss.IndexFlatIP(dimension)

        faiss_index.add(vectors)
        chunks.extend(new_chunks)
        uploaded_files.add(filename)
        save_vector_store()
        total_chunks = len(chunks)

    if track_progress:
        upload_progress = {"percent": 100, "status": "Upload complete!"}

    return total_chunks, vectors.shape[0]


def sync_uploads_directory(uploads_dir="uploads"):
    """Index any PDF files already present in uploads_dir that are not yet stored."""
    if not os.path.isdir(uploads_dir):
        return 0

    indexed_count = 0
    for name in sorted(os.listdir(uploads_dir)):
        if not name.lower().endswith(".pdf"):
            continue
        with store_lock:
            if name in uploaded_files:
                continue
        file_path = os.path.join(uploads_dir, name)
        if not os.path.isfile(file_path):
            continue
        try:
            result = index_pdf_file(file_path, name, track_progress=False)
            if result is not None:
                indexed_count += 1
                print(f"Synced existing PDF: {name} ({result[1]} vectors)")
        except Exception as exc:
            print(f"Skipping existing PDF {name}: {exc}")
    return indexed_count


load_vector_store()


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
    "in", "is", "it", "its", "of", "on", "or", "that", "the", "their", "this",
    "to", "was", "were", "which", "with", "can", "into", "such", "also", "when",
    "where", "each", "not", "only", "both", "than", "then", "they", "these",
    "those", "there", "will", "would", "could", "should", "about", "more", "some",
}

DOC_MARKER = "[NOTES]"
GEN_MARKER = "[GENERAL]"
MARKER_PREFIXES = tuple(
    marker[:k]
    for marker in (DOC_MARKER, GEN_MARKER)
    for k in range(1, len(marker))
)


def retrieve_chunks(message, top_k=3, threshold=0.40, filename_filter=None):
    """Retrieve top-k normalized PDF chunks meeting the similarity threshold."""
    with store_lock:
        if faiss_index is None or not chunks:
            return []

    question_vector = get_embedding_model().encode(
        [message],
        normalize_embeddings=True
    )

    with store_lock:
        if faiss_index is None or not chunks:
            return []
        search_k = len(chunks) if filename_filter else min(top_k, len(chunks))
        similarities, indices = faiss_index.search(question_vector, search_k)

        print("Similarities scores: ", similarities[0])
        print(f"Retrieved indices: {indices[0]}")

        retrieved = []
        for score, idx in zip(similarities[0], indices[0]):
            if idx < 0 or idx >= len(chunks) or score < threshold:
                continue

            chunk = chunks[idx]
            if filename_filter and chunk["filename"] != filename_filter:
                continue

            print(f"Score: {score}")
            print(f"Page: {chunk['page']}")
            print(f"Chunk text: {chunk['text']}")
            print("-" * 50)

            retrieved.append({
                "text": chunk["text"],
                "page": chunk["page"],
                "filename": chunk["filename"],
                "score": float(score),
                "vector": faiss_index.reconstruct(int(idx)),
            })
            if len(retrieved) >= top_k:
                break

    return retrieved


def build_chat_prompt(message, retrieved_chunks):
    """Build a plain-text prompt with [NOTES]/[GENERAL] markers when context exists."""
    if not retrieved_chunks:
        return (
            "You are a helpful school assistant.\n"
            "Answer the user's question clearly and concisely using accurate general knowledge.\n"
            "Use plain text or simple bullet points.\n\n"
            f"User question:\n{message}"
        )

    formatted_excerpts = "\n\n".join(
        f"[Excerpt {idx} | {chunk['filename']}, Page {chunk['page']}]\n{chunk['text']}"
        for idx, chunk in enumerate(retrieved_chunks, start=1)
    )

    return (
        "You are a helpful school assistant answering a student's question using uploaded notes and general knowledge.\n\n"
        "Format your response using EXACTLY these two section headers on their own lines:\n"
        "[NOTES]\n"
        "[GENERAL]\n\n"
        "Rules:\n"
        "1. Start your reply immediately with [NOTES].\n"
        "2. Under [NOTES], directly summarize the relevant concepts, definitions, or facts present in the uploaded excerpts "
        "(even if the excerpts only cover related background or general concepts rather than every specific sub-topic in the question).\n"
        "3. Under [NOTES], NEVER write negative disclaimers such as 'The excerpts do not mention...' or 'The notes do not address...'. "
        "State ONLY facts directly supported by the excerpts. If nothing in the excerpts relates to the question, leave [NOTES] blank.\n"
        "4. Under [GENERAL], explain ONLY the parts of the question not covered in [NOTES] using accurate general knowledge. "
        "Do NOT repeat what you wrote under [NOTES]. Leave [GENERAL] blank if [NOTES] completely answers the question.\n\n"
        f"Uploaded excerpts:\n{formatted_excerpts}\n\n"
        f"User question:\n{message}"
    )


class SectionStreamParser:
    """Incrementally route streamed tokens into 'document' or 'general' sections."""

    def __init__(self, has_context):
        self.has_context = has_context
        self.current_section = None if has_context else "general"
        self.buffer = ""
        self.raw_sections = {"document": [], "general": []}
        self._marker_re = re.compile(r"\[(?:NOTES|GENERAL)\]\s*:?\s*", re.IGNORECASE)

    def _emit(self, section, text):
        if not text:
            return []
        self.raw_sections[section].append(text)
        return [(section, text)]

    def feed(self, token):
        if not self.has_context:
            return self._emit("general", token)

        self.buffer += token
        emitted = []

        while self.buffer:
            match = self._marker_re.search(self.buffer)
            if match:
                before = self.buffer[:match.start()]
                if before:
                    target = self.current_section or "general"
                    emitted.extend(self._emit(target, before))

                marker_text = match.group(0).upper()
                self.current_section = "document" if "NOTES" in marker_text else "general"
                self.buffer = self.buffer[match.end():]
                continue

            # Hold back any trailing '[' prefix that might become [NOTES] or [GENERAL].
            upper_buf = self.buffer.upper()
            hold_len = 0
            for prefix in MARKER_PREFIXES:
                if upper_buf.endswith(prefix) and len(prefix) > hold_len:
                    hold_len = len(prefix)

            safe_len = len(self.buffer) - hold_len
            if safe_len <= 0:
                break

            if self.current_section is None:
                # Wait briefly for a leading [NOTES] header before assuming general text.
                stripped = self.buffer[:safe_len].lstrip()
                if not stripped:
                    self.buffer = self.buffer[safe_len:]
                    continue
                if len(stripped) < 12 and hold_len == 0:
                    break
                self.current_section = "general"

            chunk = self.buffer[:safe_len]
            self.buffer = self.buffer[safe_len:]
            emitted.extend(self._emit(self.current_section, chunk))
            break

        return emitted

    def flush(self):
        if not self.buffer:
            return []
        target = self.current_section or "general"
        text = self.buffer
        self.buffer = ""
        return self._emit(target, text)

    def get_sections(self):
        return (
            "".join(self.raw_sections["document"]).strip(),
            "".join(self.raw_sections["general"]).strip(),
        )


def _content_words(text):
    return {
        word for word in re.findall(r"[a-z0-9]+", text.lower())
        if len(word) > 2 and word not in STOPWORDS
    }


def _split_units(text):
    """Split text into sentence/line units while preserving original separators."""
    if not text.strip():
        return []

    units = []
    lines = text.splitlines(keepends=True)
    for line in lines:
        stripped = line.rstrip("\r\n")
        newline = line[len(stripped):]
        if not stripped.strip():
            if units:
                units[-1] = (units[-1][0], units[-1][1] + line)
            continue

        list_match = re.match(r"^(\s*(?:\d+\.|[-*])\s+)(.*)$", stripped)
        prefix = list_match.group(1) if list_match else ""
        body = list_match.group(2) if list_match else stripped

        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9`*\"'(])", body)
        if prefix and parts:
            parts[0] = prefix + parts[0]

        for idx, part in enumerate(parts):
            cleaned = part.strip()
            if not cleaned:
                continue
            sep = " " if idx < len(parts) - 1 else newline
            units.append((cleaned, sep))
    return units


def _join_units(units):
    parts = []
    for idx, (text, sep) in enumerate(units):
        effective_sep = sep if sep or idx == len(units) - 1 else "\n"
        parts.append(f"{text}{effective_sep}")
    return "".join(parts).strip()


DISCLAIMER_PATTERNS = (
    "do not directly address",
    "does not directly address",
    "do not address",
    "does not address",
    "do not mention",
    "does not mention",
    "not mentioned in the",
    "not covered in the",
    "no information in the",
    "excerpts focus on",
    "excerpts provided do not",
    "provided excerpts do not",
)


EMPTY_PLACEHOLDERS = {"none", "none.", "n/a", "n/a."}


def _is_empty_placeholder(text):
    return text.strip().lower() in EMPTY_PLACEHOLDERS


def _is_meta_disclaimer(text):
    lower = text.lower()
    return any(pattern in lower for pattern in DISCLAIMER_PATTERNS)


def reconcile_sections(raw_doc, raw_gen, retrieved_chunks):
    """Verify note grounding, strip meta-disclaimers, deduplicate general text, and filter sources."""
    if not retrieved_chunks:
        cleaned_gen = "" if _is_empty_placeholder(raw_gen) else raw_gen.strip()
        return "", cleaned_gen, []

    doc_units = [
        (text, sep) for text, sep in _split_units(raw_doc)
        if not _is_meta_disclaimer(text) and not _is_empty_placeholder(text)
    ]
    gen_units = [
        (text, sep) for text, sep in _split_units(raw_gen)
        if not _is_empty_placeholder(text)
    ]

    if not doc_units and not gen_units:
        return "", "", []

    all_texts = [text for text, _ in doc_units] + [text for text, _ in gen_units]
    unit_vectors = get_embedding_model().encode(all_texts, normalize_embeddings=True)
    chunk_vectors = np.asarray([c["vector"] for c in retrieved_chunks], dtype="float32")
    chunk_words = [_content_words(c["text"]) for c in retrieved_chunks]

    sim_matrix = unit_vectors @ chunk_vectors.T
    doc_count = len(doc_units)

    kept_doc = []
    kept_doc_indices = []
    moved_to_gen = []
    matched_chunk_indices = set()

    for idx, (unit_text, sep) in enumerate(doc_units):
        sims = sim_matrix[idx]
        best_chunk_idx = int(np.argmax(sims))
        max_sim = float(sims[best_chunk_idx])
        unit_words = _content_words(unit_text)
        overlap = len(unit_words & chunk_words[best_chunk_idx])

        # Keep in document_answer only if semantically/lexically grounded in a chunk.
        is_grounded = max_sim >= 0.38 or (max_sim >= 0.30 and overlap >= 2)
        if is_grounded:
            kept_doc.append((unit_text, sep))
            kept_doc_indices.append(idx)
            matched_chunk_indices.add(best_chunk_idx)
        else:
            moved_to_gen.append((unit_text, sep))

    # Keep general_answer intact rather than pulling list items into document_answer,
    # and drop general sentences that duplicate what is already covered in document_answer.
    kept_gen = list(moved_to_gen)
    if kept_doc_indices:
        doc_vecs = unit_vectors[kept_doc_indices]
        for offset, (unit_text, sep) in enumerate(gen_units):
            gen_idx = doc_count + offset
            dup_sims = unit_vectors[gen_idx] @ doc_vecs.T
            if float(np.max(dup_sims)) >= 0.72:
                continue
            kept_gen.append((unit_text, sep))
    else:
        kept_gen.extend(gen_units)

    document_answer = _join_units(kept_doc)
    general_answer = _join_units(kept_gen)

    if not document_answer:
        sources = []
    else:
        sources = [
            {
                "text": retrieved_chunks[i]["text"],
                "page": retrieved_chunks[i]["page"],
                "filename": retrieved_chunks[i]["filename"],
            }
            for i in sorted(matched_chunk_indices)
        ]

    return document_answer, general_answer, sources


def _sanitize_history(raw_history, max_messages=6):
    """Keep up to max_messages valid user/assistant turns from chat history."""
    if not isinstance(raw_history, list):
        return []
    cleaned = []
    for item in raw_history:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            cleaned.append({"role": role, "content": content.strip()})
    return cleaned[-max_messages:]


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {"message": "Invalid JSON payload."}, 400

    raw_message = data.get("message")
    message = raw_message.strip() if isinstance(raw_message, str) else ""
    if not message:
        return {"message": "Message is required."}, 400

    raw_filename = data.get("filename")
    filename_filter = os.path.basename(raw_filename.strip()) if isinstance(raw_filename, str) and raw_filename.strip() else None
    history = _sanitize_history(data.get("history"))

    print("FAISS index:", faiss_index)
    print("Number of chunks:", len(chunks))
    retrieved_chunks = retrieve_chunks(
        message, top_k=3, threshold=0.40, filename_filter=filename_filter
    )
    prompt = build_chat_prompt(message, retrieved_chunks)
    ollama_messages = history + [{"role": "user", "content": prompt}]

    response = ollama.chat(
        model="qwen2.5:3b",
        messages=ollama_messages,
        stream=True
    )

    @stream_with_context
    def generate():
        generation_start = time.perf_counter()
        first_token_time = None
        parser = SectionStreamParser(has_context=bool(retrieved_chunks))

        yield f"data: {json.dumps({'type': 'start', 'has_document_context': bool(retrieved_chunks)})}\n\n"

        for chunk in response:
            text = chunk["message"]["content"]

            if first_token_time is None:
                first_token_time = time.perf_counter()
                print("Time to first token:", round(first_token_time - generation_start, 2), "seconds")

            for section, piece in parser.feed(text):
                yield f"data: {json.dumps({'type': 'token', 'section': section, 'content': piece})}\n\n"

        for section, piece in parser.flush():
            yield f"data: {json.dumps({'type': 'token', 'section': section, 'content': piece})}\n\n"

        print("Total generation time:", round(time.perf_counter() - generation_start, 2), "seconds")

        raw_doc, raw_gen = parser.get_sections()
        print("RAW DOCUMENT SECTION:", repr(raw_doc))
        print("RAW GENERAL SECTION:", repr(raw_gen))

        document_answer, general_answer, sources = reconcile_sections(
            raw_doc, raw_gen, retrieved_chunks
        )

        if not document_answer and not general_answer:
            general_answer = "I couldn't generate a response. Please try again."

        final_data = {
            "type": "complete",
            "document_answer": document_answer,
            "general_answer": general_answer,
            "sources": sources,
        }

        yield f"data: {json.dumps(final_data)}\n\n"

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive"
        },
    )

@app.route("/upload-progress")
def get_upload_progress():
     return upload_progress

@app.route("/upload", methods=["POST"])
def upload():
    global upload_progress
    file = request.files.get("file")
    if file is None or not file.filename:
        return {"message": "No PDF file provided."}, 400

    filename = os.path.basename(file.filename)
    with store_lock:
        if filename in uploaded_files:
            return {
                "message": "This file has already been uploaded",
                "filename": filename
            }, 409

    os.makedirs("uploads", exist_ok=True)
    file_path = os.path.join("uploads", filename)
    file.save(file_path)

    try:
        result = index_pdf_file(file_path, filename, track_progress=True)
    except ValueError:
        return {
            "message": "This file has already been uploaded",
            "filename": filename
        }, 409

    if result is None:
        if os.path.exists(file_path):
            os.remove(file_path)
        upload_progress = {"percent": 0, "status": "idle"}
        return {
            "message": "No readable text found in this PDF.",
            "filename": filename
        }, 400

    total_chunks, added_vectors = result
    return {
        "filename": filename,
        "chunks": total_chunks,
        "vectors": added_vectors
    }


@app.route("/documents", methods=["GET"])
def get_documents():
    with store_lock:
        return {"documents": list_indexed_documents()}


@app.route("/documents/<path:filename>", methods=["DELETE"])
def delete_document(filename):
    global faiss_index, chunks
    safe_name = os.path.basename(filename)
    if not safe_name or safe_name != filename:
        return {"message": "Invalid filename."}, 400

    with store_lock:
        kept_indices = []
        kept_chunks = []
        for idx, chunk in enumerate(chunks):
            if chunk["filename"] != safe_name:
                kept_indices.append(idx)
                kept_chunks.append(chunk)

        removed_chunks = len(chunks) - len(kept_chunks)
        if removed_chunks > 0:
            if kept_chunks and faiss_index is not None:
                kept_vectors = np.asarray(
                    [faiss_index.reconstruct(idx) for idx in kept_indices],
                    dtype="float32",
                )
                new_index = faiss.IndexFlatIP(faiss_index.d)
                new_index.add(kept_vectors)
                faiss_index = new_index
            else:
                faiss_index = None

            chunks = kept_chunks
            uploaded_files.discard(safe_name)
            save_vector_store()

        file_path = os.path.join("uploads", safe_name)
        removed_file = False
        if os.path.exists(file_path):
            os.remove(file_path)
            removed_file = True

    if removed_chunks == 0 and not removed_file:
        return {"message": "Document not found."}, 404

    return {
        "message": f"Deleted {safe_name}",
        "filename": safe_name,
        "deleted_chunks": removed_chunks,
    }

@app.route("/")
def home():
    return render_template("index.html")


if __name__ == "__main__":
    sync_uploads_directory()
    app.run(debug=True,use_reloader= False)