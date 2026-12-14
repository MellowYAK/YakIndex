"""Fetch OAuth Client ID Metadata Documents without trusting arbitrary redirects.

Public HTTPS only, no proxies, no private/special addresses, DNS pinned to
the TLS connection. Bounded response and connection time. Never fetch JWKS
or other URLs from a document.
"""
import http.client,ipaddress,json,re,socket,ssl,time
from urllib.parse import urlsplit

def target(value):
    if not isinstance(value,str) or len(value)>2048 or not value.isascii() or any(ord(c)<33 for c in value) or "\\" in value:
        raise ValueError("Invalid client metadata URL")
    p=urlsplit(value)
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.fragment or not p.path or p.port not in (None,443) or not re.fullmatch(r"[A-Za-z0-9.-]+",p.hostname):
        raise ValueError("Client metadata requires a public HTTPS URL")
    return p

def public_addresses(host):
    addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not addresses:raise ValueError("No public address")
    for _,_,_,_,address in addresses:
        ip=ipaddress.ip_address(address[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip,"ipv4_mapped",None):
            raise ValueError("Non-public client metadata address")
    return addresses

def fetch(value):
    p=target(value);addresses=public_addresses(p.hostname)
    class Pinned(http.client.HTTPSConnection):
        def connect(self):
            family,kind,proto,_,address=addresses[0]
            sock=socket.socket(family,kind,proto)
            try:
                sock.settimeout(4);sock.connect(address)
                self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
            except BaseException:sock.close();raise
    conn=Pinned(p.hostname,443,timeout=4,context=ssl.create_default_context())
    try:
        conn.request("GET",p.path+("?" +p.query if p.query else ""),headers={"Accept":"application/json","Accept-Encoding":"identity"})
        r=conn.getresponse()
        if r.status!=200 or r.getheader("Content-Type","").split(";")[0].strip().lower()!="application/json" or r.getheader("Content-Encoding","identity").lower()!="identity":
            raise ValueError("Invalid metadata response")
        data=bytearray();deadline=time.monotonic()+8
        while True:
            if time.monotonic()>deadline:raise ValueError("Client metadata timeout")
            part=r.read1(min(4096,32769-len(data)))
            if not part:break
            data.extend(part)
            if len(data)>32768:raise ValueError("Client metadata too large")
        d=json.loads(data)
        if not isinstance(d,dict) or d.get("client_id")!=value or not isinstance(d.get("client_name"),str) or not d["client_name"].strip():
            raise ValueError("Client metadata identity mismatch")
        return d
    except http.client.HTTPException as exc:raise ValueError("Invalid metadata HTTP response") from exc
    finally:conn.close()
