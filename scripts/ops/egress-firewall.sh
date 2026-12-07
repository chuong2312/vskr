#!/usr/bin/env bash
# Tường lửa chặn kết nối RA mạng nội bộ cho máy chạy VSKR (lớp phòng thủ thứ hai chống SSRF khi nạp video bằng URL).
#
#   bash scripts/ops/egress-firewall.sh [plan]        # mặc định: chỉ in luật sẽ áp, không cần root
#   sudo bash scripts/ops/egress-firewall.sh apply    # áp luật (chạy lại không nhân đôi)
#   sudo bash scripts/ops/egress-firewall.sh status   # xem luật đang có
#   sudo bash scripts/ops/egress-firewall.sh remove   # gỡ hẳn (tự nhận nft hoặc iptables đã áp)
#
# Tuỳ chọn (đặt sau lệnh con) hoặc biến môi trường:
#   --allow <IP|CIDR>      thêm ngoại lệ cho phép đi ra (lặp được); hoặc VSKR_EGRESS_ALLOW="ip1 ip2"
#   --backend nft|iptables ép dùng nftables hoặc iptables; hoặc VSKR_EGRESS_BACKEND
#   VSKR_RESOLV_CONF       đường dẫn resolv.conf để đọc nameserver (mặc định /etc/resolv.conf)
#
# Mọi địa chỉ (--allow, nameserver) phải là IPv4/IPv6/CIDR hợp lệ; tên miền và ký tự lạ bị từ chối.
# Đích bị chặn nhận REJECT (không phải DROP) để ứng dụng lỗi ngay thay vì chờ hết giờ.
# Luật `lo accept` đứng trước nên localhost (127.0.0.1, ::1, IP eth0 của chính máy) KHÔNG được bảo vệ ở đây.
# Luật nằm trong bảng riêng (nft: inet vskr_egress; iptables: chain VSKR_EGRESS) nên gỡ không đụng luật khác.
# Luật mất khi khởi động lại WSL; xem README mục "Tường lửa egress" để tự chạy lại khi khởi động.
set -euo pipefail

TABLE="vskr_egress"
CHAIN="VSKR_EGRESS"
RESOLV="${VSKR_RESOLV_CONF:-/etc/resolv.conf}"
BACKEND="${VSKR_EGRESS_BACKEND:-auto}"
RAW_ALLOW=()
if [[ -n "${VSKR_EGRESS_ALLOW:-}" ]]; then
  # tách theo dấu cách/phẩy; mỗi phần tử sẽ được kiểm chặt trong prepare
  IFS=$', \t\n' read -r -a RAW_ALLOW <<< "${VSKR_EGRESS_ALLOW}"
fi
NS4=(); NS6=(); AL4=(); AL6=()

# 127/8 và ::1 không có trong danh sách vì `lo accept` đứng trước (luật chặn sẽ không có tác dụng).
BLOCK4=(0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 169.254.0.0/16 172.16.0.0/12
        192.0.0.0/24 192.0.2.0/24 192.168.0.0/16 198.18.0.0/15 198.51.100.0/24
        203.0.113.0/24 224.0.0.0/4 240.0.0.0/4)
BLOCK6=(::/128 64:ff9b::/96 2001::/32 2001:db8::/32 2002::/16 fc00::/7 fe80::/10 ::ffff:0:0/96 ff00::/8)
ICMP6_ALLOW_NFT="nd-neighbor-solicit, nd-neighbor-advert, nd-router-solicit, nd-router-advert, mld-listener-report, mld-listener-done, mld2-listener-report"
ICMP6_ALLOW_NUM=(133 134 135 136 131 132 143)

die() { echo "LỖI: $*" >&2; exit 1; }

# Kiểm chặt từng phần tử là IPv4/IPv6/CIDR; in dạng chuẩn hoá, mỗi dòng một phần tử. Sai thì thoát mã 1.
# Địa chỉ truyền qua argv (không ghép vào mã), nên chuỗi độc hại không chạy được.
normalize_addrs() {
  python3 -I -c '
import ipaddress, re, sys
for a in sys.argv[1:]:
    if not re.fullmatch(r"[0-9A-Fa-f:.]+(/[0-9]{1,3})?", a):
        sys.stderr.write("LỖI: địa chỉ không hợp lệ (chỉ nhận IPv4/IPv6/CIDR, không nhận tên miền): %r\n" % a)
        sys.exit(1)
    try:
        print(ipaddress.ip_network(a, strict=False) if "/" in a else ipaddress.ip_address(a))
    except ValueError:
        sys.stderr.write("LỖI: địa chỉ không hợp lệ: %r\n" % a)
        sys.exit(1)
' "$@"
}

split_family() {  # $1 = tên mảng v4, $2 = tên mảng v6; đọc stdin
  local x
  while IFS= read -r x; do
    [[ -z "$x" ]] && continue
    if [[ "$x" == *:* ]]; then eval "$2+=(\"\$x\")"; else eval "$1+=(\"\$x\")"; fi
  done
}

prepare() {
  command -v python3 >/dev/null 2>&1 || die "cần python3 để kiểm địa chỉ."
  local raw=() norm
  if [[ -r "$RESOLV" ]]; then
    mapfile -t raw < <(awk '$1 == "nameserver" && $2 != "" { print $2 }' "$RESOLV")
  fi
  if ((${#raw[@]})); then
    norm=$(normalize_addrs "${raw[@]}") || die "nameserver trong $RESOLV không hợp lệ."
    split_family NS4 NS6 <<< "$norm"
  fi
  if ((${#RAW_ALLOW[@]})); then
    norm=$(normalize_addrs "${RAW_ALLOW[@]}") || die "ngoại lệ --allow/VSKR_EGRESS_ALLOW không hợp lệ."
    split_family AL4 AL6 <<< "$norm"
  fi
}

join_comma() { local IFS=,; echo "$*"; }

plan_nft() {
  local dns4 dns6
  dns4=("${NS4[@]+"${NS4[@]}"}" "${AL4[@]+"${AL4[@]}"}")
  dns6=("${NS6[@]+"${NS6[@]}"}" "${AL6[@]+"${AL6[@]}"}")
  cat <<RULES
# Nạp bằng: nft -f - (add + delete + định nghĩa trong một lần nên chạy lại không nhân đôi)
add table inet $TABLE
delete table inet $TABLE
table inet $TABLE {
  chain output {
    type filter hook output priority 0; policy accept;
    # 1. Mọi thứ trên loopback (server, Ollama localhost:11434, DNS của WSL trên lo). Localhost KHÔNG được bảo vệ bởi tường lửa này.
    oifname "lo" accept
    # 2. Gói thuộc kết nối đã thiết lập (để trình duyệt Windows vào được server)
    ct state established,related accept
    # 3. IPv6: neighbor discovery và MLD
    icmpv6 type { $ICMP6_ALLOW_NFT } accept
    # 4. DHCP (broadcast)
    ip daddr 255.255.255.255 udp sport 68 udp dport 67 accept
RULES
  if ((${#dns4[@]})); then
    echo "    # 5. DNS tới nameserver trong $RESOLV (IPv4)"
    echo "    ip daddr { $(join_comma "${dns4[@]}") } udp dport 53 accept"
    echo "    ip daddr { $(join_comma "${dns4[@]}") } tcp dport 53 accept"
  fi
  if ((${#dns6[@]})); then
    echo "    # 5. DNS tới nameserver (IPv6)"
    echo "    ip6 daddr { $(join_comma "${dns6[@]}") } udp dport 53 accept"
    echo "    ip6 daddr { $(join_comma "${dns6[@]}") } tcp dport 53 accept"
  fi
  if ((${#AL4[@]})); then echo "    ip daddr { $(join_comma "${AL4[@]}") } accept   # ngoại lệ --allow"; fi
  if ((${#AL6[@]})); then echo "    ip6 daddr { $(join_comma "${AL6[@]}") } accept   # ngoại lệ --allow"; fi
  cat <<RULES
    # 6. Từ chối ngay (REJECT, không DROP) đích nội bộ/đặc biệt, gồm metadata 169.254.169.254
    ip daddr { $(join_comma "${BLOCK4[@]}") } counter reject with icmpx type admin-prohibited
    ip6 daddr { $(join_comma "${BLOCK6[@]}") } counter reject with icmpx type admin-prohibited
  }
}
RULES
}

# Nội dung cho iptables-restore --noflush (một khối nguyên tử). $1 = 4|6, $2 = 1 nếu cần thêm dòng gắn vào OUTPUT.
plan_iptables_family() {
  local fam=$1 jump=$2 x ns al blk rej
  if [[ $fam == 4 ]]; then ns=("${NS4[@]+"${NS4[@]}"}"); al=("${AL4[@]+"${AL4[@]}"}"); blk=("${BLOCK4[@]}"); rej="icmp-admin-prohibited"
  else ns=("${NS6[@]+"${NS6[@]}"}"); al=("${AL6[@]+"${AL6[@]}"}"); blk=("${BLOCK6[@]}"); rej="icmp6-adm-prohibited"; fi
  echo "*filter"
  echo ":$CHAIN - [0:0]"
  echo "-A $CHAIN -o lo -j ACCEPT"
  echo "-A $CHAIN -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT"
  if [[ $fam == 6 ]]; then
    for x in "${ICMP6_ALLOW_NUM[@]}"; do echo "-A $CHAIN -p ipv6-icmp --icmpv6-type $x -j ACCEPT"; done
  else
    echo "-A $CHAIN -d 255.255.255.255 -p udp --sport 68 --dport 67 -j ACCEPT"
  fi
  for x in "${ns[@]+"${ns[@]}"}" "${al[@]+"${al[@]}"}"; do
    [[ -z "$x" ]] && continue
    echo "-A $CHAIN -d $x -p udp --dport 53 -j ACCEPT"
    echo "-A $CHAIN -d $x -p tcp --dport 53 -j ACCEPT"
  done
  for x in "${al[@]+"${al[@]}"}"; do [[ -n "$x" ]] && echo "-A $CHAIN -d $x -j ACCEPT"; done
  for x in "${blk[@]}"; do echo "-A $CHAIN -d $x -j REJECT --reject-with $rej"; done
  [[ $jump == 1 ]] && echo "-I OUTPUT 1 -j $CHAIN"
  echo "COMMIT"
  return 0
}

plan_iptables() {
  echo "# iptables-restore --noflush (iptables, IPv4): khai báo chain sẽ làm rỗng chain cũ trong cùng giao dịch nên không nhân đôi, không có lúc chain rỗng"
  plan_iptables_family 4 1
  echo "# ip6tables-restore --noflush (IPv6)"
  plan_iptables_family 6 1
}

pick_backend() {
  case "$BACKEND" in
    nft|iptables) echo "$BACKEND" ;;
    auto)
      if command -v nft >/dev/null 2>&1; then echo nft
      elif command -v iptables-restore >/dev/null 2>&1; then echo iptables
      else echo none; fi ;;
    *) die "--backend phải là nft hoặc iptables" ;;
  esac
}

need_root() { [[ $(id -u) -eq 0 ]] || die "lệnh '$1' cần quyền root: chạy lại với sudo."; }

# Có bảng nft không: 0 có, 1 không; lỗi khác "không tồn tại" thì dừng.
nft_has_table() {
  local out
  if out=$(nft list table inet "$TABLE" 2>&1); then return 0; fi
  if grep -qiE "no such file|does not exist" <<< "$out"; then return 1; fi
  die "nft list lỗi: $out"
}

# Có chain iptables không ($1 = iptables|ip6tables).
ipt_has_chain() {
  local out
  if out=$("$1" -S "$CHAIN" 2>&1); then return 0; fi
  if grep -qiE "no chain/target/match|does not exist" <<< "$out"; then return 1; fi
  die "$1 -S lỗi: $out"
}

REMOVED=0
remove_iptables() {
  local c
  for c in iptables ip6tables; do
    command -v "$c" >/dev/null 2>&1 || continue
    ipt_has_chain "$c" || continue
    while "$c" -C OUTPUT -j "$CHAIN" 2>/dev/null; do "$c" -D OUTPUT -j "$CHAIN"; done
    "$c" -F "$CHAIN"
    "$c" -X "$CHAIN"
    echo "Đã gỡ chain $CHAIN ($c)."
    REMOVED=1
  done
}

reminder() {
  cat <<'MSG'

Lưu ý:
  - Kiểm cú pháp trước khi áp (nft): bash scripts/ops/egress-firewall.sh plan | sudo nft -c -f -
  - Luật mất khi khởi động lại WSL. Chạy lại 'apply', hoặc tự chạy khi khởi động (README, mục "Tường lửa egress").
  - Luật chặn MỌI chương trình trong WSL ra mạng LAN/nội bộ, không riêng VSKR (kể cả proxy trên host Windows, Tailscale 100.64/10). Mở bằng --allow.
  - Localhost (127.0.0.1, Ollama, API) KHÔNG được bảo vệ bởi luật này.
  - Gỡ: sudo bash scripts/ops/egress-firewall.sh remove
  - Xác minh: vskr doctor --egress
MSG
}

do_plan() {
  prepare
  local b; b=$(pick_backend)
  echo "# Nameserver đọc từ $RESOLV: ${NS4[*]-} ${NS6[*]-}"
  echo "# Backend: $b$([[ $b == none ]] && echo ' (chưa cài nft/iptables; in luật nftables để tham khảo)')"
  if [[ "$b" == iptables ]]; then plan_iptables; else plan_nft; fi
}

do_apply() {
  need_root apply
  prepare
  local b; b=$(pick_backend)
  [[ "$b" != none ]] || die "không có nft lẫn iptables-restore. Cài một trong hai (ví dụ: sudo apt install nftables) rồi chạy lại."
  if [[ "$b" == nft ]]; then
    command -v nft >/dev/null 2>&1 || die "không tìm thấy nft."
    plan_nft | nft -f -
    echo "Đã áp luật nftables (bảng inet $TABLE)."
  else
    local c
    for c in iptables iptables-restore ip6tables ip6tables-restore; do
      command -v "$c" >/dev/null 2>&1 || die "thiếu lệnh $c."
    done
    local j4=1 j6=1 f4 f6
    iptables -C OUTPUT -j "$CHAIN" 2>/dev/null && j4=0
    ip6tables -C OUTPUT -j "$CHAIN" 2>/dev/null && j6=0
    f4=$(mktemp); f6=$(mktemp)
    plan_iptables_family 4 "$j4" > "$f4"
    plan_iptables_family 6 "$j6" > "$f6"
    if ! iptables-restore --noflush < "$f4"; then rm -f "$f4" "$f6"; die "iptables-restore (IPv4) lỗi; chưa đổi gì."; fi
    if ! ip6tables-restore --noflush < "$f6"; then
      rm -f "$f4" "$f6"
      remove_iptables
      die "ip6tables-restore lỗi; đã gỡ phần IPv4 vừa áp, hiện không có luật nào."
    fi
    rm -f "$f4" "$f6"
    echo "Đã áp luật iptables (chain $CHAIN, IPv4 và IPv6)."
  fi
  reminder
}

do_remove() {
  need_root remove
  local found=0 any=0
  if command -v nft >/dev/null 2>&1; then
    any=1
    if nft_has_table; then nft delete table inet "$TABLE"; echo "Đã gỡ bảng nft inet $TABLE."; found=1; fi
  fi
  if command -v iptables >/dev/null 2>&1 || command -v ip6tables >/dev/null 2>&1; then
    any=1
    remove_iptables
    [[ $REMOVED == 1 ]] && found=1
  fi
  [[ $any == 1 ]] || die "không có nft lẫn iptables nên không có gì để gỡ."
  [[ $found == 1 ]] || echo "Không thấy luật VSKR nào (đã gỡ sẵn)."
}

do_status() {
  need_root status
  local found=0 c
  if command -v nft >/dev/null 2>&1 && nft_has_table; then nft list table inet "$TABLE"; found=1; fi
  for c in iptables ip6tables; do
    if command -v "$c" >/dev/null 2>&1 && ipt_has_chain "$c"; then
      "$c" -S "$CHAIN"; "$c" -C OUTPUT -j "$CHAIN" 2>/dev/null && echo "($c: OUTPUT đã nhảy vào $CHAIN)"; found=1
    fi
  done
  [[ $found == 1 ]] || { echo "Chưa áp: không có luật VSKR (nft lẫn iptables)."; return 1; }
}

CMD="plan"
if [[ $# -gt 0 && "$1" != -* ]]; then CMD="$1"; shift; fi
while [[ $# -gt 0 ]]; do
  case "$1" in
    --allow) [[ $# -ge 2 ]] || die "--allow cần một IP/CIDR"; RAW_ALLOW+=("$2"); shift 2 ;;
    --backend) [[ $# -ge 2 ]] || die "--backend cần nft hoặc iptables"; BACKEND="$2"; shift 2 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) die "tham số lạ: $1" ;;
  esac
done

case "$CMD" in
  plan) do_plan ;;
  apply) do_apply ;;
  remove) do_remove ;;
  status) do_status ;;
  *) die "lệnh con không hợp lệ: $CMD (plan|apply|remove|status)" ;;
esac
