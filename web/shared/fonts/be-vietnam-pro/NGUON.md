# Be Vietnam Pro

Font giao diện của VSKR, tự phục vụ từ `/shared/fonts/` vì CSP chỉ cho tải tài nguyên cùng nguồn (`default-src 'self'`), nên không gọi Google Fonts.

- Nguồn: gói `@fontsource/be-vietnam-pro` bản 5.3.1 (npm, tải qua cdn.jsdelivr.net), các file `woff2` đã tách theo bảng chữ: `latin`, `latin-ext`, `vietnamese`; 4 độ đậm 400, 500, 600, 700. Trình duyệt chỉ tải file chứa ký tự trang cần (`unicode-range` trong `web/shared/fonts.css`).
- Giấy phép: SIL Open Font License 1.1, xem `OFL.txt` (lấy từ github.com/google/fonts, thư mục `ofl/bevietnampro`).
- Tổng dung lượng: khoảng 212 KB cho 12 file.

SHA-256:

```
03d1b589cff172e1a670b3573e731d3380bc326f80cf83b0d3504e3188e2e074  be-vietnam-pro-latin-400-normal.woff2
b621f77d35f777023aa11ca524462d511b4b28a813adbc0e9d15a10fc61dfe4e  be-vietnam-pro-latin-500-normal.woff2
9503dec2a7c532c8331e9600bcafea287a4fd208573b8668d85ab8d8de1863c7  be-vietnam-pro-latin-600-normal.woff2
a193dd87699bd2e18ddf72dc271493ea82a23dad9f5c334d9f2a257b1e05fc30  be-vietnam-pro-latin-700-normal.woff2
f7a2811e471c2973a1179ce39da3ad6bb8082381aa8d1535ccfcbc3d6d78a052  be-vietnam-pro-latin-ext-400-normal.woff2
947d592eb7676914507ff68fc11fcf2cfdecd6ebaf0fa2af6047f66a63ea7d0f  be-vietnam-pro-latin-ext-500-normal.woff2
20cc75daeaaaa0fa8af2b616b2de2b2900f0ce14ae8e9faa47d272cedd93827f  be-vietnam-pro-latin-ext-600-normal.woff2
33d57e5bd840b03921568e08d2be1082d453e55f1ba55f421e41a1aa54e12601  be-vietnam-pro-latin-ext-700-normal.woff2
dc085e2fba3414e5c5bf1e6172f921a9f81c5859946a4ed3d63c1e470d96a9e2  be-vietnam-pro-vietnamese-400-normal.woff2
86341610cbe907eecf461c9159c168d5efb52bb1a33963813a08f520555d8e66  be-vietnam-pro-vietnamese-500-normal.woff2
97658c6f9a384f29a3005c3d96e2a0d1c810192cf68979071c290f5a377a9f99  be-vietnam-pro-vietnamese-600-normal.woff2
4f58af2d1c3e28a9ba14c51c82db2751d78344b75bdcb34de24a1031ebe59da6  be-vietnam-pro-vietnamese-700-normal.woff2
```
