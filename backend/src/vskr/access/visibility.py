"""Quy tắc quyền xem duy nhất, dùng chung cho thư viện, mở file và tìm kiếm.

Chủ sở hữu và quyền xem chỉ đọc từ metadata của học liệu (``meta.json``). Chủ ghi trên đoạn đã lập chỉ mục là bản
chép từ meta lúc chạy ``vskr index``, nên không dùng để mở quyền xem; nó chỉ là bằng chứng thêm ở đường gửi ra ngoài
(``shareable_outside``), nơi luật phải chặt hơn. Mọi chỗ cần đọc chủ, so chủ với người xem hay xét quyền đều gọi các
hàm ở đây thay vì tự viết lại (docs/plans/07-visibility-owner-rule-2026-12-19.md).
"""


def owner_of(meta: dict):
    """Chủ sở hữu ghi trong metadata: khoá ``owner`` (dạng cũ), rồi tới ``owner_id``; không có thì giá trị rỗng."""
    return meta.get("owner") or meta.get("owner_id")


def owned_by(owner, viewer_id) -> bool:
    """``owner`` có phải người xem ``viewer_id`` không; nhận cả dạng cũ ``u:<id>`` của người học.

    Người xem không có danh tính (``None`` hoặc rỗng) không bao giờ là chủ, kể cả khi meta ghi chủ ``"u:None"``.
    """
    if not viewer_id:
        return False
    return owner is not None and owner in {viewer_id, f"u:{viewer_id}"}


def is_visible(meta: dict, viewer_id=None, *, shared_only=False, admin=False) -> bool:
    """Người xem có được thấy học liệu này không.

    Admin thấy tất cả; học liệu ``public`` ai cũng thấy; còn lại chỉ chủ sở hữu thấy, và không ai thấy
    khi ``shared_only`` (chỉ xem phần dùng chung). Metadata thiếu ``visibility`` được coi là ``private``.
    """
    if admin:
        return True
    visibility = meta.get("visibility", "private")
    if visibility == "public":
        return True
    if shared_only:
        return False
    return owned_by(owner_of(meta), viewer_id)


def shareable_outside(meta: dict, chunk_owner=None) -> bool:
    """Học liệu có được gửi ra dịch vụ ngoài máy (Gemini) không: chặt hơn ``is_visible(meta, None)``.

    Chỉ ``visibility: public`` VÀ (không có chủ, tức học liệu admin nạp, hoặc admin đã duyệt công khai:
    ``visibility_set_by: admin``). Nội dung có chủ mà ``public`` không qua màn duyệt (lỗi ingest trước 2026-12-14 ghi
    ``public`` cho video người học tải lên) không được gửi đi. ``chunk_owner`` là chủ ghi trên đoạn sắp gửi: chủ ghi ở
    meta hay ở đoạn đều tính là có chủ, nên meta cũ thiếu chủ không làm đoạn của người học bị coi là học liệu admin.
    """
    if meta.get("visibility") != "public":
        return False
    owner = owner_of(meta) or chunk_owner
    return not owner or meta.get("visibility_set_by") == "admin"
