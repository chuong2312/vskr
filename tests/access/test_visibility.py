import unittest

from vskr.access.visibility import is_visible, owned_by, owner_of, shareable_outside


class TestOwnerHelpers(unittest.TestCase):
    def test_owner_of_reads_legacy_owner_key_then_owner_id(self):
        cases = [
            ({"owner": "a", "owner_id": "b"}, "a"),
            ({"owner_id": "b"}, "b"),
            ({"owner": "", "owner_id": "b"}, "b"),
            ({"visibility": "private"}, None),
        ]
        for meta, expected in cases:
            with self.subTest(meta=meta):
                self.assertEqual(owner_of(meta), expected)

    def test_owned_by_accepts_legacy_u_prefix_only_for_the_same_viewer(self):
        self.assertTrue(owned_by("42", "42"))
        self.assertTrue(owned_by("u:42", "42"))
        self.assertTrue(owned_by("g:h:abc", "g:h:abc"))
        self.assertFalse(owned_by("u:42", "43"))
        self.assertFalse(owned_by("42", None))
        self.assertFalse(owned_by(None, None))

    def test_owned_by_never_matches_a_viewer_without_identity(self):
        """Trước đây ``owner in {None, "u:None"}`` khớp meta ghi chủ đúng chuỗi "u:None" (soát bảo mật 2026-12-19)."""
        for owner in ("u:None", "None", "", "u:"):
            for viewer in (None, ""):
                with self.subTest(owner=owner, viewer=viewer):
                    self.assertFalse(owned_by(owner, viewer))
        self.assertFalse(is_visible({"owner_id": "u:None", "visibility": "private"}, None))

    def test_owner_written_only_on_chunks_does_not_open_private_content(self):
        """Quyền xem chỉ đọc meta: meta thiếu chủ thì nội dung riêng tư chỉ admin thấy (kế hoạch 07, D1)."""
        legacy = {"video_id": "v1", "visibility": "private"}
        self.assertFalse(is_visible(legacy, "u1"))
        self.assertTrue(is_visible(legacy, None, admin=True))


class TestVisibilityMatrix(unittest.TestCase):
    def test_anonymous_guest_learner_and_admin_visibility_matrix(self):
        private_by_learner = {"owner_id": "learner-a", "visibility": "private"}
        private_by_guest = {"owner_id": "guest-a", "visibility": "private"}
        public = {"owner_id": "learner-b", "visibility": "public"}

        cases = [
            ("anonymous", None, False, public, True),
            ("anonymous", None, False, private_by_learner, False),
            ("guest-own-private", "guest-a", False, private_by_guest, True),
            ("guest-other-private", "guest-a", False, private_by_learner, False),
            ("learner-own-private", "learner-a", False, private_by_learner, True),
            ("learner-other-private", "learner-a", False, private_by_guest, False),
            ("admin-public", None, True, public, True),
            ("admin-private", None, True, private_by_learner, True),
        ]
        for label, viewer_id, admin, metadata, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(is_visible(metadata, viewer_id, admin=admin), expected)

    def test_shared_only_guest_scope_excludes_its_own_private_content(self):
        own_private = {"owner_id": "guest-a", "visibility": "private"}
        self.assertFalse(is_visible(own_private, "guest-a", shared_only=True))


class TestShareableOutside(unittest.TestCase):
    def test_only_unowned_or_admin_approved_public(self):
        cases = [
            ({"visibility": "public"}, True),  # học liệu admin nạp, không có chủ
            ({"visibility": "public", "owner_id": "u1"}, False),  # có chủ, public không qua duyệt
            ({"visibility": "public", "owner_id": "u1", "visibility_set_by": "admin"}, True),
            ({"visibility": "public", "owner": "u1", "visibility_set_by": "owner"}, False),
            ({"visibility": "pending", "visibility_set_by": "admin"}, False),
            ({"visibility": "private"}, False),
            ({}, False),
        ]
        for meta, expected in cases:
            with self.subTest(meta=meta):
                self.assertEqual(shareable_outside(meta), expected)

    def test_owner_written_on_the_chunk_blocks_sending_unless_admin_approved(self):
        """Đường gửi ra ngoài chặt hơn quyền xem: chủ ghi trên đoạn cũng tính là có chủ."""
        unowned_public = {"visibility": "public"}
        self.assertTrue(shareable_outside(unowned_public, chunk_owner=None))
        self.assertFalse(shareable_outside(unowned_public, chunk_owner="u1"))
        self.assertTrue(shareable_outside({**unowned_public, "visibility_set_by": "admin"}, chunk_owner="u1"))
        self.assertFalse(shareable_outside({"visibility": "private"}, chunk_owner=None))


if __name__ == "__main__":
    unittest.main()
