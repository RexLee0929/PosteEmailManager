import argparse
import ipaddress
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def address(host):
    try:
        return x509.IPAddress(ipaddress.IPv4Address(host))
    except ValueError:
        if (len(host) > 253 or re.fullmatch('[0-9.]+', host) or any(
                not re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                for label in host.split('.'))):
            raise ValueError('Expected a DNS name or IPv4 address')
        return x509.DNSName(host)


def issue(name, folder, stem, ca=None, san=None):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(timezone.utc)
    signer, issuer = ca if ca else (key, None)
    expires = min(issuer.not_valid_after_utc, now + timedelta(days=365)) if issuer else now + timedelta(days=3650)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer.subject if issuer else subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(expires)
            .add_extension(x509.BasicConstraints(ca=not ca, path_length=None if ca else 0), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, not ca, not ca, False, False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False))
    if ca:
        purpose = ExtendedKeyUsageOID.SERVER_AUTH if san else ExtendedKeyUsageOID.CLIENT_AUTH
        cert = cert.add_extension(x509.ExtendedKeyUsage([purpose]), critical=False)
    if san:
        cert = cert.add_extension(x509.SubjectAlternativeName([san]), critical=False)
    signed = cert.sign(signer, hashes.SHA256())
    with (folder / (stem + '.key')).open('xb') as stream:
        stream.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    with (folder / (stem + '.pem')).open('xb') as stream:
        stream.write(signed.public_bytes(serialization.Encoding.PEM))
    return key, signed


def generate(root, host, site):
    if not re.fullmatch('default|[a-f0-9]{16}', site):
        raise ValueError('Invalid site ID')
    san = address(host)
    server, client = root / 'server', root / site
    if client.exists():
        raise ValueError('Site already issued. Use the existing files or move the site directory offline before rotation.')
    if (root / 'ca.key').exists():
        key = serialization.load_pem_private_key((root / 'ca.key').read_bytes(), password=None)
        cert = x509.load_pem_x509_certificate((root / 'ca.pem').read_bytes())
        existing = x509.load_pem_x509_certificate((server / 'server.pem').read_bytes())
        existing.verify_directly_issued_by(cert)
        if (key.public_key() != cert.public_key() or san not in existing.extensions.get_extension_for_class(
                x509.SubjectAlternativeName).value or existing.not_valid_after_utc <= datetime.now(timezone.utc)):
            raise ValueError('Check CA, server name and certificate expiry')
        ca = key, cert
    else:
        if any(root.iterdir()):
            raise ValueError('Use a dedicated empty directory for initial issuance')
        server.mkdir(mode=0o700)
        ca = issue('PEM Collector CA', root, 'ca')
        issue('PEM Collector Listener', server, 'server', ca, san)
        (server / 'ca.pem').write_bytes(ca[1].public_bytes(serialization.Encoding.PEM))
    client.mkdir(mode=0o700)
    _, cert = issue('PEM Collector ' + site, client, 'client', ca)
    (client / 'ca.pem').write_bytes(ca[1].public_bytes(serialization.Encoding.PEM))
    print('Site:', site, 'Client expires:', cert.not_valid_after_utc.date())
    print('Client SHA-256:', cert.fingerprint(hashes.SHA256()).hex())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Issue dedicated collector mTLS certificates offline')
    parser.add_argument('host', type=str.lower)
    parser.add_argument('site')
    parser.add_argument('--output', type=Path, default=Path('/out'))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        generate(args.output, args.host, args.site)
    except (ValueError, OSError, TypeError, x509.ExtensionNotFound) as exc:
        parser.error(str(exc))
