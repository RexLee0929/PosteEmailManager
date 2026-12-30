import ipaddress


# https://www.cloudflare.com/ips-v4/ and https://www.cloudflare.com/ips-v6/
CLOUDFLARE = tuple(map(ipaddress.ip_network, '''
173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18
108.162.192.0/18 190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17
162.158.0.0/15 104.16.0.0/13 104.24.0.0/14 172.64.0.0/13 131.0.72.0/22
2400:cb00::/32 2606:4700::/32 2803:f800::/32 2405:b500::/32 2405:8100::/32 2a06:98c0::/29 2c0f:f248::/32
'''.split()))


def parse(text):
    if not text or '%' in text:
        raise ValueError()
    ip = ipaddress.ip_address(text.strip())
    return getattr(ip, 'ipv4_mapped', None) or ip


def resolve(peer, headers, proxies):
    ip = parse(peer)
    if not any(ip in n for n in proxies):
        return ip
    chain = headers.get('X-Forwarded-For', '').split(',')
    if len(chain) > 16:
        raise ValueError()
    for item in reversed(chain):
        if not any(ip in n for n in proxies):
            break
        ip = parse(item)
        if any(ip in n for n in CLOUDFLARE) and 'CF-Connecting-IP' in headers:
            return parse(headers['CF-Connecting-IP'])
    return ip
