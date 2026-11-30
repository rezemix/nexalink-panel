"""VLESS + gRPC + TLS — транспорт для CDN (Cloudflare проксирует gRPC как HTTP/2).

Отличие от WebSocket: нет рукопожатия Upgrade, данные идут как gRPC-поток,
поэтому часть DPI-фильтров, режущих WebSocket, на него не срабатывает.
"""
import secrets
from urllib.parse import quote, urlencode

from .base import Protocol

CERT_DIR = "/etc/vpnagent/certs"


class VlessGrpcTls(Protocol):
    id = "vless_grpc_tls"
    title = "VLESS + gRPC + TLS"
    core = "xray"
    transport = "tcp"
    default_port = 443
    fields = [
        {"key": "domain",      "title": "Домен (A-запись на IP ноды)", "default": ""},
        {"key": "cdn_domain",  "title": "Домен CDN для ссылок (пусто — напрямую)", "default": ""},
        {"key": "path",        "title": "Service name (gRPC)",          "default": ""},
        {"key": "fingerprint", "title": "uTLS fingerprint",             "default": "chrome"},
        {"key": "exit_node",   "title": "Выход через ноду (имя, пусто — напрямую)", "default": ""},
    ]

    def generate_settings(self, given):
        s = super().generate_settings(given)
        if not s.get("domain"):
            raise ValueError("Для gRPC+TLS нужен домен")
        s["path"] = (s.get("path") or secrets.token_hex(6)).strip("/")
        return s

    def certificates(self, ib):
        return [ib["settings"]["domain"]]

    def xray_inbound(self, ib, users):
        s = ib["settings"]
        d = f"{CERT_DIR}/{s['domain']}"
        return {
            "tag": ib["tag"],
            "listen": "0.0.0.0",
            "port": ib["port"],
            "protocol": "vless",
            "settings": {
                "clients": [{"id": u["uuid"], "email": u["uuid"]} for u in users],
                "decryption": "none",
            },
            "streamSettings": {
                "network": "grpc",
                "security": "tls",
                "grpcSettings": {"serviceName": s["path"]},
                "tlsSettings": {
                    "serverName": s["domain"],
                    "alpn": ["h2", "http/1.1"],
                    "certificates": [{"certificateFile": f"{d}/fullchain.pem", "keyFile": f"{d}/key.pem"}],
                },
            },
            "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
        }

    def link(self, ib, node, user, name):
        s = ib["settings"]
        host = s.get("cdn_domain") or s["domain"]
        port = 443 if s.get("cdn_domain") else ib["port"]
        params = {
            "encryption": "none", "security": "tls", "sni": host, "fp": s["fingerprint"],
            "alpn": "h2", "type": "grpc", "serviceName": s["path"], "mode": "gun",
        }
        return f"vless://{user['uuid']}@{host}:{port}?{urlencode(params)}#{quote(name)}"

    def singbox(self, ib, node, user, name):
        s = ib["settings"]
        return {
            "type": "vless", "tag": name, "server": s.get("cdn_domain") or s["domain"],
            "server_port": 443 if s.get("cdn_domain") else ib["port"], "uuid": user["uuid"],
            "tls": {"enabled": True, "server_name": s.get("cdn_domain") or s["domain"],
                    "alpn": ["h2"], "utls": {"enabled": True, "fingerprint": s["fingerprint"]}},
            "transport": {"type": "grpc", "service_name": s["path"]},
        }

    def clash(self, ib, node, user, name):
        s = ib["settings"]
        return {
            "name": name, "type": "vless", "server": s.get("cdn_domain") or s["domain"],
            "port": 443 if s.get("cdn_domain") else ib["port"], "uuid": user["uuid"],
            "udp": True, "tls": True, "servername": s.get("cdn_domain") or s["domain"],
            "client-fingerprint": s["fingerprint"], "network": "grpc",
            "grpc-opts": {"grpc-service-name": s["path"]},
        }


PROTOCOL = VlessGrpcTls()
