import ipaddress
import json


LAN = ('127.0.0.1/32', '::1/128', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7')
LAN_NETWORKS = tuple(map(ipaddress.ip_network, LAN))
PROXY_IP_HEADER = 'X-PEM-Client-IP'


def read_policy(path):
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    required = {'trusted_proxies', 'allow', 'deny'}
    switches = ('allow_lan', 'use_proxy_ip_header')
    if (not isinstance(data, dict) or set(data).difference(switches) != required or
            any(type(data.get(key, False)) is not bool for key in switches)):
        raise ValueError('access policy')
    nets = {}
    for key in required:
        entries = data[key]
        if not isinstance(entries, list) or not all(isinstance(entry, str) for entry in entries):
            raise ValueError('access policy')
        nets[key] = tuple(ipaddress.ip_network(entry, strict=True) for entry in entries)
    nets.update({key: data.get(key, False) for key in switches})
    if nets['allow_lan']:
        nets['allow'] += LAN_NETWORKS
    return nets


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


def resolve(peer, headers, proxies, *, allow_lan=False, use_proxy_ip_header=False):
    peer = parse(peer)
    trusted = any(peer in net for net in proxies)
    if not trusted:
        if (allow_lan and ('X-Forwarded-For' in headers or use_proxy_ip_header and PROXY_IP_HEADER in headers)
                and any(peer in net for net in LAN_NETWORKS)):
            raise ValueError('untrusted LAN proxy')
        return peer, peer, 'direct', False
    if use_proxy_ip_header:
        ip = parse(headers.get(PROXY_IP_HEADER))
        if any(ip in net for net in proxies):
            raise ValueError('proxy address supplied as client')
        return ip, peer, 'proxy', True
    if 'X-Forwarded-For' not in headers:
        return peer, peer, 'peer', True
    chain = headers['X-Forwarded-For'].split(',')
    if len(chain) > 16:
        raise ValueError()
    ip = peer
    for item in reversed(chain):
        if not any(ip in net for net in proxies):
            break
        ip = parse(item)
        if any(ip in net for net in CLOUDFLARE) and 'CF-Connecting-IP' in headers:
            return parse(headers['CF-Connecting-IP']), peer, 'cloudflare', True
    return ip, peer, 'peer' if any(ip in net for net in proxies) else 'forwarded', True
