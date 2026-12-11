"""Tách từ tiếng Việt, chấm điểm BM25 và gộp thứ hạng bằng RRF hoặc tổ hợp lồi."""
import unittest

from vskr.retrieval.bm25 import BM25, tokenize
from vskr.retrieval.fusion import convex_fuse, rrf_fuse


class TestRetrievalLogic(unittest.TestCase):
    def test_tokenize_nfc(self):
        a = tokenize("Biến số")
        b = tokenize("Bie\u0302\u0301n so\u0302\u0301")  # dạng tổ hợp
        self.assertEqual(tokenize("Biến"), tokenize("Bie\u0302\u0301n"))
        self.assertEqual(a[0], "biến")
        self.assertEqual(len(b), 2)

    def test_bm25_ranks_relevant_first(self):
        docs = ["khai báo biến trong python", "vòng lặp for và while", "hàm và tham số"]
        bm = BM25([tokenize(d) for d in docs])
        s = bm.scores(tokenize("khai báo biến"))
        self.assertEqual(max(range(3), key=lambda i: s[i]), 0)
        self.assertEqual(bm.scores(tokenize("không có từ này")), [0.0, 0.0, 0.0])

    def test_bm25_scores_use_only_authorized_documents_for_idf(self):
        bm = BM25([
            ["sharedterm"],
            ["sharedterm", "private"],
            ["sharedterm", "private"],
        ])

        score = bm.scores(["sharedterm"], allowed_docs=[True, False, False])

        self.assertAlmostEqual(score[0], 0.28768207245178085)
        self.assertEqual(score[1:], [0.0, 0.0])

    def test_rrf(self):
        fused = rrf_fuse([[1, 2, 3], [3, 1, 4]], k=60)
        ids = [i for i, _ in fused]
        self.assertEqual(ids[0], 1)  # 1: hạng 1 và 2; 3: hạng 3 và 1 -> 1 cao hơn
        self.assertEqual(set(ids), {1, 2, 3, 4})
        self.assertGreater(fused[0][1], fused[-1][1])

    def test_rrf_weights_scale_individual_rankings(self):
        rankings = [[10, 20], [10, 30], [99, 20]]
        self.assertEqual(rrf_fuse(rankings, k=60), rrf_fuse(rankings, k=60, weights=[1.0, 1.0, 1.0]))

        weighted = dict(rrf_fuse(rankings, k=60, weights=[1.0, 1.0, 0.2]))
        self.assertGreater(weighted[10], weighted[99])
        self.assertAlmostEqual(weighted[99], 0.2 / 61.0)

        zero_graph = dict(rrf_fuse(rankings, k=60, weights=[1.0, 1.0, 0.0]))
        self.assertNotIn(99, zero_graph)

        with self.assertRaises(ValueError):
            rrf_fuse([[1], [2]], weights=[1.0])

    def test_convex_fuse_min_max_and_edge_cases(self):
        vec_map = {1: 0.90, 2: 0.80, 3: 0.70}
        bm25_map = {2: 10.0, 4: 2.0}
        fused = convex_fuse([vec_map, bm25_map], weights=[0.6, 0.4])
        scores = dict(fused)
        # doc 1: 0.6 * 1.0 + 0.4 * 0.0 = 0.6; doc 2: 0.6 * 0.5 + 0.4 * 1.0 = 0.7
        self.assertEqual([doc for doc, _ in fused], [2, 1, 3, 4])
        self.assertAlmostEqual(scores[2], 0.7)
        self.assertAlmostEqual(scores[1], 0.6)
        self.assertAlmostEqual(scores[3], 0.0)
        self.assertAlmostEqual(scores[4], 0.0)

        # max == min > 0 gán 1.0; max == min <= 0 gán 0.0; sắp (-score, doc_id).
        single_pos = convex_fuse([{5: 3.5, 2: 3.5}], weights=[1.0])
        self.assertEqual(single_pos, [(2, 1.0), (5, 1.0)])
        all_zero = convex_fuse([{5: 0.0, 2: 0.0}], weights=[1.0])
        self.assertEqual(all_zero, [(2, 0.0), (5, 0.0)])
        self.assertEqual(convex_fuse([]), [])

        with self.assertRaises(ValueError):
            convex_fuse([{1: 1.0}], weights=[0.5, 0.5])


if __name__ == "__main__":
    unittest.main()
