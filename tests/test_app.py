import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR))

import app as rag_app


class TestSectionStreamParser(unittest.TestCase):
    def test_split_markers_across_char_tokens(self):
        parser = rag_app.SectionStreamParser(has_context=True)
        text = "  [NOTES]\nTCP is reliable.\n[GENERAL]\nUDP is faster."
        events = []
        for ch in text:
            events.extend(parser.feed(ch))
        events.extend(parser.flush())

        doc, gen = parser.get_sections()
        self.assertEqual(doc, "TCP is reliable.")
        self.assertEqual(gen, "UDP is faster.")
        self.assertTrue(any(sec == "document" for sec, _ in events))
        self.assertTrue(any(sec == "general" for sec, _ in events))

    def test_missing_markers_defaults_to_general(self):
        parser = rag_app.SectionStreamParser(has_context=True)
        for tok in ["Here ", "is an ", "answer without markers."]:
            parser.feed(tok)
        parser.flush()
        self.assertEqual(parser.get_sections(), ("", "Here is an answer without markers."))

    def test_short_text_with_trailing_bracket_prefix(self):
        parser = rag_app.SectionStreamParser(has_context=True)
        parser.feed("Hi [N")
        parser.feed("OTES]\nFrom notes.")
        parser.flush()
        self.assertEqual(parser.get_sections(), ("From notes.", "Hi"))

    def test_no_context_routes_directly_to_general(self):
        parser = rag_app.SectionStreamParser(has_context=False)
        emitted = parser.feed("[NOTES] literal text")
        emitted.extend(parser.flush())
        self.assertEqual(emitted, [("general", "[NOTES] literal text")])
        self.assertEqual(parser.get_sections(), ("", "[NOTES] literal text"))


class TestRagApp(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.orig_vs_dir = rag_app.VECTOR_STORE_DIR
        self.orig_index_path = rag_app.FAISS_INDEX_PATH
        self.orig_chunks_path = rag_app.CHUNKS_PATH

        rag_app.VECTOR_STORE_DIR = self.tmp_dir.name
        rag_app.FAISS_INDEX_PATH = str(Path(self.tmp_dir.name) / "faiss.index")
        rag_app.CHUNKS_PATH = str(Path(self.tmp_dir.name) / "chunks.json")

        rag_app.faiss_index = None
        rag_app.chunks = []
        rag_app.uploaded_files = set()
        rag_app.upload_progress = {"percent": 0, "status": "idle"}
        self.client = rag_app.app.test_client()

    def tearDown(self):
        for test_name in ("test_shop_bike.pdf", "test_receipt.pdf"):
            p = REPO_DIR / "uploads" / test_name
            if p.exists():
                p.unlink()
        rag_app.VECTOR_STORE_DIR = self.orig_vs_dir
        rag_app.FAISS_INDEX_PATH = self.orig_index_path
        rag_app.CHUNKS_PATH = self.orig_chunks_path
        rag_app.faiss_index = None
        rag_app.chunks = []
        rag_app.uploaded_files = set()
        self.tmp_dir.cleanup()

    def _upload_sample(self, src_name, target_name):
        pdf_path = REPO_DIR / "uploads" / src_name
        with pdf_path.open("rb") as f:
            return self.client.post(
                "/upload",
                data={"file": (f, target_name)},
                content_type="multipart/form-data",
            )

    def test_chat_input_validation(self):
        self.assertEqual(self.client.post("/chat", data="bad", content_type="text/plain").status_code, 400)
        self.assertEqual(self.client.post("/chat", json={}).status_code, 400)
        self.assertEqual(self.client.post("/chat", json={"message": "   "}).status_code, 400)

    def test_sync_uploads_directory(self):
        sync_dir = Path(self.tmp_dir.name) / "sync_uploads"
        sync_dir.mkdir()
        shutil.copy(REPO_DIR / "uploads" / "shop_bike.pdf", sync_dir / "synced_bike.pdf")

        synced = rag_app.sync_uploads_directory(str(sync_dir))
        self.assertEqual(synced, 1)
        self.assertIn("synced_bike.pdf", rag_app.uploaded_files)

        # Second sync is a no-op because file is already indexed
        self.assertEqual(rag_app.sync_uploads_directory(str(sync_dir)), 0)

    def test_persistence_filter_history_and_delete(self):
        self.assertEqual(self._upload_sample("shop_bike.pdf", "test_shop_bike.pdf").status_code, 200)
        self.assertEqual(self._upload_sample("receipt.pdf", "test_receipt.pdf").status_code, 200)

        # Simulate restart from persisted vector store
        rag_app.faiss_index = None
        rag_app.chunks = []
        rag_app.uploaded_files = set()
        rag_app.load_vector_store()
        self.assertEqual(rag_app.uploaded_files, {"test_receipt.pdf", "test_shop_bike.pdf"})

        # Filtered query + multi-turn history forwarding
        bike_chunk = next(c for c in rag_app.chunks if c["filename"] == "test_shop_bike.pdf")
        bike_line = bike_chunk["text"].splitlines()[0].strip() or bike_chunk["text"][:80]

        captured_messages = []

        def fake_chat(model, messages, stream):
            captured_messages.extend(messages)
            return iter([
                {"message": {"content": f"[NOTES]\n{bike_line}\n[GENERAL]\nPrimary keys identify rows."}}
            ])

        history = [
            {"role": "system", "content": "ignored"},
            {"role": "user", "content": "Turn 1"},
            {"role": "assistant", "content": "Reply 1"},
        ]
        with patch.object(rag_app.ollama, "chat", side_effect=fake_chat):
            chat_res = self.client.post(
                "/chat",
                json={
                    "message": bike_line,
                    "filename": "test_shop_bike.pdf",
                    "history": history,
                },
            )

        self.assertEqual(chat_res.status_code, 200)
        self.assertEqual([m["role"] for m in captured_messages], ["user", "assistant", "user"])
        events = [
            json.loads(line[6:])
            for line in chat_res.get_data(as_text=True).split("\n\n")
            if line.startswith("data: ")
        ]
        final = events[-1]
        self.assertTrue(all(s["filename"] == "test_shop_bike.pdf" for s in final["sources"]))

        # Partial and final deletes
        self.assertEqual(self.client.delete("/documents/sub/test_receipt.pdf").status_code, 400)
        self.assertEqual(self.client.delete("/documents/missing.pdf").status_code, 404)
        self.assertEqual(self.client.delete("/documents/test_receipt.pdf").status_code, 200)
        self.assertEqual(
            [d["filename"] for d in self.client.get("/documents").get_json()["documents"]],
            ["test_shop_bike.pdf"],
        )

        self.assertEqual(self.client.delete("/documents/test_shop_bike.pdf").status_code, 200)
        self.assertFalse(Path(rag_app.FAISS_INDEX_PATH).exists())
        self.assertFalse(Path(rag_app.CHUNKS_PATH).exists())
        self.assertEqual(self._upload_sample("shop_bike.pdf", "test_shop_bike.pdf").status_code, 200)

    def test_numbered_list_and_none_placeholder_reconciliation(self):
        self.assertEqual(self._upload_sample("shop_bike.pdf", "test_shop_bike.pdf").status_code, 200)
        bike_chunk = next(c for c in rag_app.chunks if c["filename"] == "test_shop_bike.pdf")
        first_line = bike_chunk["text"].splitlines()[0].strip() or "bicycle"

        mock_stream = [
            {
                "message": {
                    "content": (
                        f"[NOTES]\n1. **bicycle**: {first_line} bno model size\n"
                        "2. **rental**: rno date time cost sno bno\n"
                        "[GENERAL]\nNone."
                    )
                }
            }
        ]
        with patch.object(rag_app.ollama, "chat", return_value=iter(mock_stream)):
            chat_res = self.client.post("/chat", json={"message": "bicycle rental tables"})
        self.assertEqual(chat_res.status_code, 200)
        events = [
            json.loads(line[6:])
            for line in chat_res.get_data(as_text=True).split("\n\n")
            if line.startswith("data: ")
        ]
        final = events[-1]
        self.assertIn("1. **bicycle**", final["document_answer"])
        self.assertIn("2. **rental**", final["document_answer"])
        self.assertEqual(final["general_answer"], "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
