#!/usr/bin/env bash
# Tường lửa chặn kết nối RA mạng nội bộ cho máy chạy VSKR (chống SSRF khi nạp video bằng URL).
#
#   bash scripts/ops/egress-firewall.sh [plan]   # mặc định: chỉ in luật sẽ áp, không cần root
#   sudo bash scripts/ops/egress-firewall.sh apply    # áp luật (chạy lại không nhân đôi)
#   sudo bash scripts/ops/egress-firewall.sh status   # xem luật đang có
#   sudo bash scripts/ops/egress-firewall.sh remove   # gỡ hẳn
#
# Tuỳ chọn (đặt sau lệnh con) hoặc biến môi trường:
#   --allow <IP|CIDR>      thêm ngoại lệ cho phép đi ra (lặp được); hoặc VSKR_EGRESS_ALLOW="ip1 ip2"
#   --backend nft|iptables ép dùng nftables hoặc iptables; hoặc VSKR_EGRESS_BACKEND
#   VSKR_RESOLV_CONF       đường dẫn resolv.conf để đọc nameserver (mặc định /etc/resolv.conf)
#
# Luật nằm trong bảng riêng (nft: inet vskr_egress; iptables: chain VSKR_EGRESS) nên gỡ không đụng luật khác.
# Luật mất khi khởi động lại WSL; xem README mục "Tường lửa egress" để tự chạy lại khi khởi động.
set -euo pipefail

TABLE="vskr_egress"
CHAIN="VSKR_EGRESS"
RESOLV="${VSKR_RESOLV_CONF:-/etc/resolv.conf}"
BACKEND="${VSKR_EGRESS_BACKEND:-auto}"
ALLOW=()
if [[ -n "${VSKR_EGRESS_ALLOW:-}" ]]; then
  # shellcheck disable=SC2206
  ALLOW=(${VSKR_EGRESS_ALLOW//,/ })
fi

BLOCK4=(0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12
        192.168.0.0/16 224.0.0.0/4 240.0.0.0/4)
BLOCK6=(::1/128 fc00::/7 fe80::/10 ::ffff:0:0/96 ff00::/8)

die() { echo "LỖI: $*" >&2; exit 1; }

is_v6() { [[ "$1" == *:* ]]; }

# Đọc nameserver từ resolv.conf (mỗi dòng một IP).
nameservers() {
  [[ -r "$RESOLV" ]] || return 0
  awk '$1 == "nameserver" && $2 != "" { sub(/%.*/, "", $2); print $2 }' "$RESOLV"
}

# Danh sách địa chỉ được miễn (nameserver + ngoại lệ), tách theo họ IP.
exempt_list() {  # $1 = 4|6
  local x
  { nameservers; printf '%s\n' "${ALLOW[@]+"${ALLOW[@]}"}"; } | while read -r x; do
    [[ -z "$x" ]] && continue
    if is_v6 "$x"; then [[ "$1" == 6 ]] && echo "$x"; else [[ "$1" == 4 ]] && echo "$x"; fi
  done | sort -u
}

join_comma() { local IFS=,; echo "$*"; }

plan_nft() {
  local ex4 ex6 al4 al6 b4 b6 x
  mapfile -t ex4 < <(exempt_list 4)
  mapfile -t ex6 < <(exempt_list 6)
  al4=(); al6=()
  for x in "${ALLOW[@]+"${ALLOW[@]}"}"; do
    if is_v6 "$x"; then al6+=("$x"); else al4+=("$x"); fi
  done
  b4=$(join_comma "${BLOCK4[@]}")
  b6=$(join_comma "${BLOCK6[@]}")
  cat <<RULES
# Nạp bằng: nft -f - (add + delete + định nghĩa trong một lần nên chạy lại không nhân đôi)
add table inet $TABLE
delete table inet $TABLE
table inet $TABLE {
  chain output {
    type filter hook output priority 0; policy accept;
    # 1. Mọi thứ trên loopback (server, Ollama localhost:11434, DNS của WSL trên lo)
    oifname "lo" accept
    # 2. Gói thuộc kết nối đã thiết lập (để trình duyệt Windows vào được server)
    ct state established,related accept
    # 3. Neighbor discovery IPv6
    icmpv6 type { nd-neighbor-solicit, nd-neighbor-advert, nd-router-solicit, nd-router-advert } accept
RULES
  if ((${#ex4[@]})); then
    echo "    # 4. DNS tới nameserver trong $RESOLV và ngoại lệ cấu hình (IPv4)"
    echo "    ip daddr { $(join_comma "${ex4[@]}") } udp dport 53 accept"
    echo "    ip daddr { $(join_comma "${ex4[@]}") } tcp dport 53 accept"
    if ((${#al4[@]})); then
      echo "    ip daddr { $(join_comma "${al4[@]}") } accept   # ngoại lệ --allow"
    fi
  fi
  if ((${#ex6[@]})); then
    echo "    # 4. DNS tới nameserver và ngoại lệ (IPv6)"
    echo "    ip6 daddr { $(join_comma "${ex6[@]}") } udp dport 53 accept"
    echo "    ip6 daddr { $(join_comma "${ex6[@]}") } tcp dport 53 accept"
    if ((${#al6[@]})); then
      echo "    ip6 daddr { $(join_comma "${al6[@]}") } accept   # ngoại lệ --allow"
    fi
  fi
  cat <<RULES
    # 5. Chặn đích nội bộ/đặc biệt (gồm metadata 169.254.169.254)
    ip daddr { $b4 } counter drop
    ip6 daddr { $b6 } counter drop
  }
}
RULES
}

plan_iptables() {
  local ex x
  echo "# iptables (dự phòng): chain $CHAIN gắn vào OUTPUT; nạp lại sẽ flush chain trước nên không nhân đôi"
  for fam in 4 6; do
    local cmd="iptables"; [[ $fam == 6 ]] && cmd="ip6tables"
    echo "$cmd -N $CHAIN 2>/dev/null || true"
    echo "$cmd -F $CHAIN"
    echo "$cmd -A $CHAIN -o lo -j ACCEPT"
    echo "$cmd -A $CHAIN -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT"
    [[ $fam == 6 ]] && echo "ip6tables -A $CHAIN -p ipv6-icmp -j ACCEPT"
    mapfile -t ex < <(exempt_list "$fam")
    for x in "${ex[@]+"${ex[@]}"}"; do
      echo "$cmd -A $CHAIN -d $x -p udp --dport 53 -j ACCEPT"
      echo "$cmd -A $CHAIN -d $x -p tcp --dport 53 -j ACCEPT"
    done
    for x in "${ALLOW[@]+"${ALLOW[@]}"}"; do
      if { is_v6 "$x" && [[ $fam == 6 ]]; } || { ! is_v6 "$x" && [[ $fam == 4 ]]; }; then
        echo "$cmd -A $CHAIN -d $x -j ACCEPT"
      fi
    done
    if [[ $fam == 4 ]]; then for x in "${BLOCK4[@]}"; do echo "$cmd -A $CHAIN -d $x -j DROP"; done
    else for x in "${BLOCK6[@]}"; do echo "$cmd -A $CHAIN -d $x -j DROP"; done; fi
    echo "$cmd -C OUTPUT -j $CHAIN 2>/dev/null || $cmd -I OUTPUT 1 -j $CHAIN"
  done
}

pick_backend() {
  case "$BACKEND" in
    nft|iptables) echo "$BACKEND" ;;
    auto)
      if command -v nft >/dev/null 2>&1; then echo nft
      elif command -v iptables >/dev/null 2>&1; then echo iptables
      else echo none; fi ;;
    *) die "--backend phải là nft hoặc iptables" ;;
  esac
}

need_root() { [[ $(id -u) -eq 0 ]] || die "lệnh '$1' cần quyền root: chạy lại với sudo."; }

need_backend() {
  local b; b=$(pick_backend)
  [[ "$b" != none ]] || die "không có nft lẫn iptables. Cài một trong hai (ví dụ: sudo apt install nftables) rồi chạy lại."
  command -v "$b" >/dev/null 2>&1 || die "không tìm thấy lệnh $b."
  echo "$b"
}

reminder() {
  cat <<'MSG'

Lưu ý:
  - Luật mất khi khởi động lại WSL (wsl --shutdown, tắt máy...). Chạy lại 'apply', hoặc tự chạy khi khởi động (README, mục "Tường lửa egress").
  - Luật chặn MỌI chương trình trong WSL ra mạng LAN/nội bộ, không riêng VSKR (ví dụ máy in, NAS, SSH sang máy khác trong LAN).
  - Gỡ: sudo bash scripts/ops/egress-firewall.sh remove
  - Xác minh: vskr doctor --egress
MSG
}

do_plan() {
  local b; b=$(pick_backend)
  echo "# Nameserver đọc từ $RESOLV: $(nameservers | tr '\n' ' ')"
  echo "# Backend: $b$([[ $b == none ]] && echo ' (chưa cài nft/iptables; in luật nftables để tham khảo)')"
  if [[ "$b" == iptables ]]; then plan_iptables; else plan_nft; fi
}

do_apply() {
  need_root apply
  local b; b=$(need_backend)
  if [[ "$b" == nft ]]; then
    plan_nft | nft -f -
    echo "Đã áp luật nftables (bảng inet $TABLE)."
  else
    plan_iptables | bash -e
    echo "Đã áp luật iptables (chain $CHAIN)."
  fi
  reminder
}

do_remove() {
  need_root remove
  local b; b=$(need_backend)
  if [[ "$b" == nft ]]; then
    nft delete table inet "$TABLE" 2>/dev/null && echo "Đã gỡ bảng inet $TABLE." || echo "Không có bảng inet $TABLE (đã gỡ sẵn)."
  else
    local c
    for c in iptables ip6tables; do
      while "$c" -D OUTPUT -j "$CHAIN" 2>/dev/null; do :; done
      "$c" -F "$CHAIN" 2>/dev/null || true
      "$c" -X "$CHAIN" 2>/dev/null || true
    done
    echo "Đã gỡ chain $CHAIN."
  fi
}

do_status() {
  need_root status
  local b; b=$(need_backend)
  if [[ "$b" == nft ]]; then
    nft list table inet "$TABLE" 2>/dev/null || { echo "Chưa áp: không có bảng inet $TABLE."; return 1; }
  else
    iptables -S "$CHAIN" 2>/dev/null || { echo "Chưa áp: không có chain $CHAIN."; return 1; }
    ip6tables -S "$CHAIN" 2>/dev/null || true
  fi
}

CMD="plan"
if [[ $# -gt 0 && "$1" != -* ]]; then CMD="$1"; shift; fi
while [[ $# -gt 0 ]]; do
  case "$1" in
    --allow) [[ $# -ge 2 ]] || die "--allow cần một IP/CIDR"; ALLOW+=("$2"); shift 2 ;;
    --backend) [[ $# -ge 2 ]] || die "--backend cần nft hoặc iptables"; BACKEND="$2"; shift 2 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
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
