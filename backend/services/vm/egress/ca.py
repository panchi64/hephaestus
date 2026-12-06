"""The certificate authority conversation machines trust, so their HTTPS can be read.

It lives in this process's memory only. Every conversation machine is made by this process
and deleted when it stops (``ConversationMachines._delete_orphans``), so no machine
outlives the key it trusts, and nothing on disk can be used to read another installation's
traffic.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import ssl
import tempfile
from collections import OrderedDict
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

_LIFETIME = dt.timedelta(days=397)
#: Guest clocks drift; a certificate dated a little earlier is accepted after a resume.
_BACKDATE = dt.timedelta(days=1)
_MAX_LEAVES = 512
#: Only HTTP/1.1 is relayed, so every client is told so in the handshake.
ALPN = ["http/1.1"]


class EgressCA:
    """A CA key and the leaf certificates it signs, one per host name, made on first use."""

    def __init__(self, name: str = "Hephaestus egress") -> None:
        self._key: ec.EllipticCurvePrivateKey = ec.generate_private_key(ec.SECP256R1())
        self._name: x509.Name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        now = dt.datetime.now(dt.UTC)
        self._not_before: dt.datetime = now - _BACKDATE
        self._not_after: dt.datetime = now + _LIFETIME
        self._cert: x509.Certificate = (
            self._builder(self._name, self._key.public_key())
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(self._key.public_key()), critical=False
            )
            .sign(self._key, hashes.SHA256())
        )
        self._leaves: OrderedDict[str, ssl.SSLContext] = OrderedDict()

    @property
    def pem(self) -> str:
        """The CA certificate a machine adds to its trust store."""
        return self._cert.public_bytes(serialization.Encoding.PEM).decode()

    def context_for(self, host: str) -> ssl.SSLContext:
        """A server context presenting a certificate for ``host``."""
        context = self._leaves.get(host)
        if context is None:
            context = self._leaves[host] = self._leaf_context(host)
            while len(self._leaves) > _MAX_LEAVES:
                _ = self._leaves.popitem(last=False)
        else:
            self._leaves.move_to_end(host)
        return context

    def _builder(
        self, subject: x509.Name, key: ec.EllipticCurvePublicKey
    ) -> x509.CertificateBuilder:
        return (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(self._name)
            .public_key(key)
            .serial_number(x509.random_serial_number())
            .not_valid_before(self._not_before)
            .not_valid_after(self._not_after)
        )

    def _leaf_context(self, host: str) -> ssl.SSLContext:
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host[:64])])
        cert = (
            self._builder(subject, key.public_key())
            .add_extension(x509.SubjectAlternativeName([_alt_name(host)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self._key.public_key()),
                critical=False,
            )
            .sign(self._key, hashes.SHA256())
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.set_alpn_protocols(ALPN)
        chain = cert.public_bytes(serialization.Encoding.PEM)
        secret = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        # `ssl` loads a key only from a file, so it is written to a private (0700) folder
        # and removed as soon as it is read.
        with tempfile.TemporaryDirectory(prefix="heph-leaf-") as folder:
            path = Path(folder) / "leaf.pem"
            _ = path.write_bytes(secret + chain)
            context.load_cert_chain(path)
        return context


def _alt_name(host: str) -> x509.GeneralName:
    """The name a client checks the certificate against: an IP literal as an address, and a
    host name as its ASCII (punycode) form, which is the only form a DNS name may take."""
    try:
        return x509.IPAddress(ipaddress.ip_address(host))
    except ValueError:
        return x509.DNSName(host.encode("idna").decode("ascii"))
