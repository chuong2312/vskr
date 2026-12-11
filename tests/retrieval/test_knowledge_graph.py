import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from vskr.config import load_config, video_dir
from vskr.retrieval import index as index_mod
from vskr.retrieval.knowledge_graph import build_graph, keywords, search_graph
from vskr.util import write_json


class TestKnowledgeGraph(unittest.TestCase):
    def setUp(self):
        self.chunks = [
            {
                "chunk_id": "video-a:0000", "video_id": "video-a",
                "start": 12.0, "end": 28.0,
                "text": "Docker Compose điều phối container và service trong dự án.",
                "source_types": ["speech"],
            },
            {
                "chunk_id": "video-a:0001", "video_id": "video-a",
                "start": 40.0, "end": 55.0,
                "text": "Container đóng gói ứng dụng và thư viện cần thiết.",
                "source_types": ["speech"],
            },
            {
                "chunk_id": "doc-1:0000", "document_id": "doc-1",
                "title": "Tài liệu Docker", "start": 2, "end": 2,
                "text": "Docker Compose khai báo service và mạng container.",
                "source_types": ["doc"],
            },
        ]
        self.graph = build_graph(self.chunks)

    def test_segments_and_document_sections_are_timestamped_source_nodes(self):
        nodes = {node["chunk_id"]: node for node in self.graph["nodes"] if node["kind"] != "concept"}
        self.assertEqual(nodes["video-a:0000"]["kind"], "video_segment")
        self.assertEqual(nodes["video-a:0000"]["start"], 12.0)
        self.assertEqual(nodes["doc-1:0000"]["kind"], "document_section")
        self.assertEqual(nodes["doc-1:0000"]["document_id"], "doc-1")

    def test_graph_links_shared_concept_across_video_and_document(self):
        mentions = {
            (edge["from"], edge["to"])
            for edge in self.graph["edges"] if edge["type"] == "MENTIONS"
        }
        self.assertIn(("concept:docker", "source:video-a:0000"), mentions)
        self.assertIn(("concept:docker", "source:doc-1:0000"), mentions)

    def test_query_traverses_cooccurrence_to_retrieve_supporting_segment(self):
        hits = search_graph(self.graph, self.chunks, "Docker", top_k=3)
        ids = [hit["chunk"]["chunk_id"] for hit in hits]
        self.assertIn("video-a:0000", ids)
        self.assertIn("video-a:0001", ids)
        self.assertIn("doc-1:0000", ids)
        self.assertEqual(hits[0]["chunk"]["chunk_id"], "video-a:0000")

    def test_unknown_query_returns_no_graph_hits(self):
        self.assertEqual(search_graph(self.graph, self.chunks, "quantum xyzzy"), [])


def _video_chunks(*texts):
    return [{"chunk_id": f"v:{i:04d}", "video_id": "v", "start": i * 60.0, "end": i * 60.0 + 50,
             "text": text, "source_types": ["speech"]} for i, text in enumerate(texts)]


class TestGraphRanking(unittest.TestCase):
    """Đoạn khớp nhiều khái niệm (và khái niệm hiếm) phải đứng trước, không xếp theo thứ tự index."""

    def _ids(self, hits):
        return [hit["chunk"]["chunk_id"] for hit in hits]

    def test_chunk_matching_more_query_concepts_ranks_first(self):
        chunks = _video_chunks(
            "nhiều thành viên đã thành công",          # chỉ khớp "thành", lại đứng đầu index
            "cpu gồm alu cu và thanh ghi",              # khớp "cpu" và "gồm"
            "thành phố lớn được thành lập",            # chỉ khớp "thành"
        )
        hits = search_graph(build_graph(chunks), chunks, "CPU gồm những thành phần nào?", top_k=3)
        self.assertEqual(hits[0]["chunk"]["chunk_id"], "v:0001")
        self.assertGreater(hits[0]["score"], hits[1]["score"])

    def test_rare_concept_outweighs_common_concept(self):
        chunks = _video_chunks(
            "thành phố thành lập",
            "thành viên thành công",
            "thanh ghi nằm trong cpu",
            "thành tích thành quả",
        )
        hits = search_graph(build_graph(chunks), chunks, "cpu thành", top_k=4)
        self.assertEqual(hits[0]["chunk"]["chunk_id"], "v:0002")

    def test_short_concept_does_not_match_inside_another_word(self):
        chunks = _video_chunks("chi phí lưu trữ cao", "phần mềm được chia thành hai loại")
        hits = search_graph(build_graph(chunks), chunks, "Phần mềm chia thành mấy loại?", top_k=5)
        concepts = {term for hit in hits for term in hit["matched_concepts"]}
        self.assertIn("chia", concepts)
        self.assertNotIn("chi", concepts)
        self.assertNotIn("v:0000", self._ids(hits))

    def test_multi_word_relation_concept_still_matches_as_phrase(self):
        chunks = _video_chunks("docker compose khởi chạy nhiều container cùng lúc", "học về mạng máy tính")

        def extractor(_chunk):
            return [{"head": "Docker Compose", "relation": "USES", "tail": "container",
                     "evidence": "docker compose khởi chạy nhiều container"}]

        graph = build_graph(chunks, relation_extractor=extractor)
        hits = search_graph(graph, chunks, "dùng docker compose để làm gì", top_k=2)
        self.assertEqual(hits[0]["chunk"]["chunk_id"], "v:0000")
        self.assertIn("docker compose", hits[0]["matched_concepts"])
        # Cụm từ chỉ khớp khi đứng liền nhau và đủ cả từ, không khớp một phần.
        partial = search_graph(graph, chunks, "dockerx compose", top_k=2)
        self.assertNotIn("docker compose", {t for hit in partial for t in hit["matched_concepts"]})


class _DummyEmbedder:
    """Bộ nhúng giả kích thước cố định để kiểm thử lập chỉ mục offline."""
    def encode_passages(self, texts):
        vecs = np.ones((len(texts), 4), dtype=np.float32)
        vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
        return vecs


class TestCleanKnowledgeGraph(unittest.TestCase):
    """Kiểm thử lọc từ khẩu ngữ, cụm 2 âm tiết, giới hạn CO_OCCURS và bảo toàn quan hệ verified."""

    def test_clean_keywords_filters_colloquial_prioritizes_tech_and_adds_bigrams(self):
        text = (
            "Anh em xem nhé, thầy mở file pg_hba.conf rồi cấu hình thanh ghi và bộ nhớ. "
            "Thanh ghi phối hợp cùng bộ nhớ trong pgAdmin4 luôn nhé anh em."
        )
        legacy = keywords(text, limit=8, clean=False)
        self.assertIn("anh", legacy)
        self.assertIn("em", legacy)

        cleaned = keywords(text, limit=8, clean=True)
        for noisy in ("anh", "em", "thầy", "xem", "mở", "rồi", "luôn"):
            self.assertNotIn(noisy, cleaned)
        self.assertIn("pg_hba", cleaned)
        self.assertIn("pgadmin4", cleaned)
        self.assertIn("thanh ghi", cleaned)
        self.assertIn("bộ nhớ", cleaned)

    def test_clean_build_graph_caps_co_occurs_drops_high_df_and_rejects_colloquial_relations(self):
        extra_terms = "alpha_1 beta_2 gamma_3 delta_4 eps_5 zeta_6 eta_7 theta_8 iota_9 kappa_10"
        chunks = _video_chunks(
            f"anh em học postgres tablespace {extra_terms}",
            *[f"anh em dùng postgres ở bài {i} với dữ liệu mẫu" for i in range(1, 10)],
        )

        def extractor(chunk):
            if chunk["chunk_id"] != "v:0000":
                return []
            return [
                {"head": "anh", "relation": "USES", "tail": "postgres",
                 "evidence": "anh em học postgres"},
                {"head": "postgres", "relation": "USES", "tail": "tablespace",
                 "evidence": "học postgres tablespace"},
            ]

        graph = build_graph(chunks, max_keywords_per_segment=12, relation_extractor=extractor, clean_concepts=True)
        node_ids = {node["id"] for node in graph["nodes"]}
        self.assertNotIn("concept:anh", node_ids)
        self.assertNotIn("concept:em", node_ids)

        co_chunk0 = [
            edge for edge in graph["edges"]
            if edge["type"] == "CO_OCCURS" and edge.get("evidence_chunk_id") == "v:0000"
        ]
        # Tối đa 8 khái niệm đồng xuất hiện mỗi đoạn -> tối đa C(8, 2) = 28 cạnh, và bỏ postgres (10/10 > 35%).
        self.assertLessEqual(len(co_chunk0), 28)
        self.assertFalse(any("concept:postgres" in (e["from"], e["to"]) for e in co_chunk0))

        verified = [(e["from"], e["to"], e["type"]) for e in graph["edges"] if e.get("verified")]
        self.assertIn(("concept:postgres", "concept:tablespace", "USES"), verified)
        self.assertFalse(any("concept:anh" in pair[:2] for pair in verified))

    def test_search_graph_clean_concepts_filters_legacy_graph_without_rebuild(self):
        chunks = _video_chunks(
            "anh em cấu hình pg_wal để ghi nhật ký giao dịch",
            *["anh em xem database chung ở đoạn phụ" for _ in range(9)],
        )
        # Dựng đồ thị kiểu cũ: nút concept:em và concept:database xuất hiện ở 10/10 đoạn (100% > 35%).
        legacy_graph = build_graph(chunks, clean_concepts=False)

        noisy_hits = search_graph(legacy_graph, chunks, "anh em cho hỏi pg_wal trong database dùng làm gì",
                                  top_k=10, clean_concepts=False)
        self.assertEqual(len(noisy_hits), 10)

        clean_hits = search_graph(legacy_graph, chunks, "anh em cho hỏi pg_wal trong database dùng làm gì",
                                  top_k=10, clean_concepts=True, max_df_ratio=0.35)
        self.assertEqual([h["chunk"]["chunk_id"] for h in clean_hits], ["v:0000"])
        self.assertEqual(clean_hits[0]["matched_concepts"], ["pg_wal"])

    def test_index_build_preserves_valid_verified_relations_when_extractor_empty(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cfg = load_config()
        cfg["paths"]["data_dir"] = str(tmp)
        cfg["chunk"]["min_chars"] = 5
        cfg["chunk"]["use_code_text"] = False
        cfg["knowledge_graph"]["extract_relations"] = False

        v1 = video_dir(cfg, "v1")
        write_json(v1 / "meta.json", {"video_id": "v1", "title": "PG", "duration": 90, "url": "u"})
        write_json(v1 / "transcript.json", {"segments": [
            {"start": 0, "end": 40, "text": "Anh em thấy PostgreSQL dùng thư mục pg_wal để ghi nhật ký."},
            {"start": 50, "end": 85, "text": "Tablespace giúp tách ổ đĩa vật lý cho bảng lớn."},
        ]})
        write_json(v1 / "scenes.json", {"scene_starts": [0, 50]})

        index_mod.build(cfg, _DummyEmbedder())
        loaded_first = index_mod.load(cfg)
        chunk0_id = loaded_first.chunks[0]["chunk_id"]
        chunk1_id = loaded_first.chunks[1]["chunk_id"]

        # Giả lập đồ thị cũ có 3 cạnh verified: 1 hợp lệ, 1 khẩu ngữ ("em"), 1 bằng chứng không còn khớp.
        old_graph = dict(loaded_first.graph)
        old_graph["nodes"] = list(old_graph["nodes"]) + [
            {"id": "concept:postgresql", "kind": "concept", "label": "PostgreSQL"},
            {"id": "concept:pg_wal", "kind": "concept", "label": "pg_wal"},
            {"id": "concept:em", "kind": "concept", "label": "em"},
            {"id": "concept:tablespace", "kind": "concept", "label": "Tablespace"},
            {"id": "concept:raid", "kind": "concept", "label": "raid"},
        ]
        old_graph["edges"] = list(old_graph["edges"]) + [
            {
                "from": "concept:postgresql", "to": "concept:pg_wal", "type": "USES", "weight": 1,
                "evidence": "PostgreSQL dùng thư mục pg_wal", "evidence_chunk_id": chunk0_id, "verified": True,
            },
            {
                "from": "concept:em", "to": "concept:pg_wal", "type": "USES", "weight": 1,
                "evidence": "Anh em thấy PostgreSQL dùng thư mục pg_wal", "evidence_chunk_id": chunk0_id, "verified": True,
            },
            {
                "from": "concept:tablespace", "to": "concept:raid", "type": "USES", "weight": 1,
                "evidence": "câu bằng chứng cũ không còn trong đoạn", "evidence_chunk_id": chunk1_id, "verified": True,
            },
        ]
        write_json(Path(tmp) / "index" / "knowledge_graph.json", old_graph)

        # 1. Mặc định preserve_relations=False: không tự động chép lại cạnh cũ.
        cfg["knowledge_graph"]["clean_concepts"] = True
        cfg["knowledge_graph"]["extract_relations"] = True
        cfg["knowledge_graph"]["preserve_relations"] = False
        with unittest.mock.patch.object(index_mod, "_relation_extractor", return_value=None):
            index_mod.build(cfg, _DummyEmbedder())
        rebuilt_default = index_mod.load(cfg)
        self.assertEqual(
            [e for e in rebuilt_default.graph["edges"] if e.get("verified") and e.get("evidence")],
            [],
        )

        # 2. Đặt extract_relations=False thì dù preserve_relations=True vẫn không chép lại quan hệ LLM cũ.
        write_json(Path(tmp) / "index" / "knowledge_graph.json", old_graph)
        cfg["knowledge_graph"]["extract_relations"] = False
        cfg["knowledge_graph"]["preserve_relations"] = True
        index_mod.build(cfg, _DummyEmbedder())
        rebuilt_disabled = index_mod.load(cfg)
        self.assertEqual(
            [e for e in rebuilt_disabled.graph["edges"] if e.get("verified") and e.get("evidence")],
            [],
        )

        # 3. Cả extract_relations=True và preserve_relations=True: giữ cạnh hợp lệ ở đoạn chưa trích mới,
        # kể cả khi Ollama trích được đoạn khác rồi lỗi giữa chừng.
        old_graph_partial = dict(old_graph)
        old_graph_partial["nodes"] = list(old_graph["nodes"]) + [
            {"id": "concept:ổ đĩa", "kind": "concept", "label": "ổ đĩa"},
        ]
        old_graph_partial["edges"] = list(old_graph["edges"]) + [
            {
                "from": "concept:tablespace", "to": "concept:ổ đĩa", "type": "USES", "weight": 1,
                "evidence": "Tablespace giúp tách ổ đĩa", "evidence_chunk_id": chunk1_id, "verified": True,
            },
        ]
        write_json(Path(tmp) / "index" / "knowledge_graph.json", old_graph_partial)
        cfg["knowledge_graph"]["extract_relations"] = True
        cfg["knowledge_graph"]["preserve_relations"] = True

        def partial_extractor(chunk):
            if chunk["chunk_id"] == chunk0_id:
                return [{"head": "PostgreSQL", "relation": "USES", "tail": "pg_wal",
                         "evidence": "PostgreSQL dùng thư mục pg_wal"}]
            return []  # giả lập Ollama lỗi/timeout ở các đoạn còn lại

        with unittest.mock.patch.object(index_mod, "_relation_extractor", return_value=partial_extractor):
            index_mod.build(cfg, _DummyEmbedder())
        rebuilt = index_mod.load(cfg)
        verified_edges = sorted(
            (e["from"], e["to"], e["type"])
            for e in rebuilt.graph["edges"]
            if e.get("verified") and e.get("evidence")
        )
        self.assertEqual(
            verified_edges,
            [
                ("concept:postgresql", "concept:pg_wal", "USES"),
                ("concept:tablespace", "concept:ổ đĩa", "USES"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
