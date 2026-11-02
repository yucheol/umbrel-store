# Surfshark OpenVPN credentials must never be written into this public
# repository. They are read from two small files that only exist in the
# app data folder on this Umbrel:
#
#   data/surfshark-user.txt       first line = OpenVPN username
#   data/surfshark-password.txt   first line = OpenVPN password
#
# Create them once over SSH after installing the app (see README.md in
# this folder), then restart the app.
APP_DIR="$(readlink -f "$(dirname "${BASH_SOURCE[0]}")")"
QBIT_DATA_DIR="${APP_DATA_ROOT:-${APP_DIR}/data}"
export APP_QBITTORRENT_OPENVPN_USER="$(head -n 1 "${QBIT_DATA_DIR}/surfshark-user.txt" 2>/dev/null)"
export APP_QBITTORRENT_OPENVPN_PASSWORD="$(head -n 1 "${QBIT_DATA_DIR}/surfshark-password.txt" 2>/dev/null)"
