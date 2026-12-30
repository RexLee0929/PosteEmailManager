import argparse
import ipaddress
import json
import re
import runpy
from pathlib import Path


ROOT = Path(__file__).resolve().parent
IMAGE = runpy.run_path(str(ROOT.parent / 'src' / 'release.py'))['IMAGE']


def main():
    cli = argparse.ArgumentParser(description='Generate PEM Compose files for a shared HTTPS domain')
    cli.add_argument('--domain', required=True)
    cli.add_argument('--allow', action='append', default=[], metavar='IP_OR_CIDR')
    cli.add_argument('--poste-data', default='/home/Poste.io/data')
    cli.add_argument('--same-host', action='store_true')
    cli.add_argument('--logs-only', action='store_true')
    cli.add_argument('--output', type=Path, default=Path('pem-config'))
    args = cli.parse_args()
    host = args.domain.lower()
    if (len(host) > 253 or '.' not in host or re.fullmatch(r'[.0-9]+', host) or any(
            not re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in host.split('.'))):
        cli.error('Use a DNS name without https://, port or path')
    data = args.poste_data
    if (not data.startswith('/') or any(not p or p.strip() != p or p in ('.', '..') for p in data[1:].split('/'))
            or not data.isprintable() or any(c in data for c in "':,$\\\"")):
        cli.error('Use an absolute Linux Poste data directory without a trailing slash')
    try:
        allow = [ipaddress.ip_network(entry, strict=True) for entry in args.allow]
    except ValueError as exc:
        cli.error(str(exc))
    if any(not network.prefixlen for network in allow):
        cli.error('Specify the administrator address or a restricted network')
    base = ROOT / 'guide' / ('same-https' if args.same_host else 'remote-https')
    manager = Path('.') if args.same_host else Path('pem')
    files = {}
    for src in base.rglob('*'):
        if src.name not in ('docker-compose.yml', 'Caddyfile'):
            continue
        body = src.read_text(encoding='utf8').replace('manager.example.com', host)
        if args.logs_only:
            body = ''.join(line for line in body.splitlines(True) if not any(
                f':/data/{name}:ro' in line for name in ('queue/smtp', 'queue/submission', 'quarantine')))
        body = body.replace('${PEM_IMAGE:-rexlee929/posteemailmanager:latest}', IMAGE)
        files[src.relative_to(base)] = body.replace('/home/Poste.io/data/', data + '/')
    if len(files) != (2 if args.same_host else 3):
        cli.error('Incomplete template directory')
    policy = dict(trusted_proxies=['172.27.0.1/32'], allow_lan=True, allow=[str(n) for n in allow], deny=[])
    files[manager / 'policy/access.json'] = json.dumps(policy, indent=2) + '\n'
    try:
        args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    except FileExistsError:
        cli.error('Output already exists; choose a new directory with --output')
    for path, body in files.items():
        target = args.output / path
        target.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
        with target.open('x', encoding='utf8', newline='\n') as f:
            f.write(body)
        print(target)


if __name__ == '__main__':
    main()
