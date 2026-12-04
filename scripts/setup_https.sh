#!/usr/bin/env bash
set -euo pipefail

# Generate a trusted local Root CA + SAN-matched server certificate
# for HaptiGuide AI HTTPS on Ubuntu LAN IP + localhost.
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CERT_DIR="$PROJECT_DIR/certs"
mkdir -p "$CERT_DIR"

LAN_IP="$(hostname -I | tr ' ' '\n' | grep -E '^(192\.168\.|10\.|172\.(1[6-9]|2[0-9]|3[0-1])\.)' | grep -v '^172\.17\.' | head -n1 || true)"
if [[ -z "$LAN_IP" ]]; then
  LAN_IP="$(hostname -I | awk '{print $1}')"
fi

echo "Detected LAN IP: $LAN_IP"

if command -v mkcert >/dev/null 2>&1; then
  echo "Using mkcert..."
  mkcert -install
  mkcert -cert-file "$CERT_DIR/server.crt" -key-file "$CERT_DIR/server.key" "$LAN_IP" localhost 127.0.0.1
  CAROOT="$(mkcert -CAROOT)"
  if [[ -f "$CAROOT/rootCA.pem" ]]; then
    cp "$CAROOT/rootCA.pem" "$CERT_DIR/haptiguide-rootCA.crt"
  fi
  echo "Done via mkcert!"
  exit 0
fi

echo "mkcert not found — generating OpenSSL local Root CA + SAN certificate..."

# 1. Create Root CA (only once if missing)
if [[ ! -f "$CERT_DIR/haptiguide-rootCA.key" || ! -f "$CERT_DIR/haptiguide-rootCA.crt" ]]; then
  openssl genrsa -out "$CERT_DIR/haptiguide-rootCA.key" 2048
  openssl req -x509 -new -nodes -key "$CERT_DIR/haptiguide-rootCA.key" \
    -sha256 -days 1825 \
    -subj "/C=IN/ST=TN/O=HaptiGuide AI/CN=HaptiGuide Local Root CA" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,digitalSignature,cRLSign,keyCertSign" \
    -out "$CERT_DIR/haptiguide-rootCA.crt"
fi

# 2. Create server key + CSR + SAN config matching LAN_IP, localhost, 127.0.0.1
cat > "$CERT_DIR/san.cnf" << EOF
[req]
default_bits = 2048
prompt = no
default_md = sha256
distinguished_name = dn
req_extensions = req_ext

[dn]
C = IN
ST = TN
O = HaptiGuide AI
CN = $LAN_IP

[req_ext]
subjectAltName = @alt_names

[alt_names]
DNS.1 = localhost
IP.1 = 127.0.0.1
IP.2 = $LAN_IP
EOF

openssl genrsa -out "$CERT_DIR/server.key" 2048
openssl req -new -key "$CERT_DIR/server.key" -out "$CERT_DIR/server.csr" -config "$CERT_DIR/san.cnf"

cat > "$CERT_DIR/v3.ext" << EOF
authorityKeyIdentifier=keyid,issuer
basicConstraints=CA:FALSE
keyUsage = digitalSignature, nonRepudiation, keyEncipherment, dataEncipherment
extendedKeyUsage = serverAuth
subjectAltName = @alt_names

[alt_names]
DNS.1 = localhost
IP.1 = 127.0.0.1
IP.2 = $LAN_IP
EOF

openssl x509 -req -in "$CERT_DIR/server.csr" \
  -CA "$CERT_DIR/haptiguide-rootCA.crt" \
  -CAkey "$CERT_DIR/haptiguide-rootCA.key" \
  -CAcreateserial \
  -out "$CERT_DIR/server.crt" \
  -days 825 -sha256 -extfile "$CERT_DIR/v3.ext"

rm -f "$CERT_DIR/server.csr" "$CERT_DIR/san.cnf" "$CERT_DIR/v3.ext"
chmod 600 "$CERT_DIR/server.key" "$CERT_DIR/haptiguide-rootCA.key"

echo "Generated:"
echo "  Root CA (install on Android): $CERT_DIR/haptiguide-rootCA.crt"
echo "  Server Cert (SAN=$LAN_IP):   $CERT_DIR/server.crt"
echo "  Server Key:                   $CERT_DIR/server.key"
