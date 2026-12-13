import unittest

from vskr.access.visibility import is_visible, shareable_outside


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


if __name__ == "__main__":
    unittest.main()
