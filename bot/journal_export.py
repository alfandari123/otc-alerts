"""Encrypted journal export for the external tracker app.

The repo is public, so the journal itself must never be published in plain
text. Each run writes journal_export.enc.json next to state.bin on the
`state` branch: the journal.export() JSON encrypted to a public key whose
private half lives only on the owner's sync machine (never in this repo,
never in GitHub secrets).

Scheme (hybrid, standard primitives from `cryptography`, already a
dependency): ephemeral X25519 keypair -> HKDF-SHA256 -> AES-256-GCM.
Envelope: {"v":1,"alg":"X25519-HKDF-SHA256-AESGCM","epk":b64,"nonce":b64,"ct":b64}

Transport: the envelope JSON is appended to state.bin after SEPARATOR.
The existing workflow already saves state.bin to the `state` branch every
run, so no workflow change is needed (the GitHub App cannot edit workflows).
The sync script fetches state.bin, extracts the envelope and decrypts it
with the private key. The Fernet state token itself is untouched.
"""
import base64
import json
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey, X25519PublicKey)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import config, journal

PATH = "journal_export.enc.json"
SEPARATOR = b"\n--journal-export-v1--\n"   # never occurs inside a Fernet token
ALG = "X25519-HKDF-SHA256-AESGCM"
_INFO = b"otc-alerts journal export v1"


def _derive(shared, epk_raw):
    return HKDF(algorithm=hashes.SHA256(), length=32,
                salt=epk_raw, info=_INFO).derive(shared)


def encrypt_export(st, public_key_b64=None):
    """journal.export(st) encrypted to the configured public key -> envelope dict."""
    pub_raw = base64.b64decode(public_key_b64 or config.JOURNAL_EXPORT_PUBLIC_KEY)
    pub = X25519PublicKey.from_public_bytes(pub_raw)
    eph = X25519PrivateKey.generate()
    epk_raw = eph.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key = _derive(eph.exchange(pub), epk_raw)
    nonce = os.urandom(12)
    plain = json.dumps(journal.export(st), ensure_ascii=False,
                       separators=(",", ":")).encode()
    ct = AESGCM(key).encrypt(nonce, plain, _INFO)
    b64 = lambda b: base64.b64encode(b).decode()
    return {"v": 1, "alg": ALG, "epk": b64(epk_raw),
            "nonce": b64(nonce), "ct": b64(ct)}


def write_encrypted_export(st, path=PATH):
    """Write the encrypted export atomically. Raises on failure; callers
    wrap it so an export problem can never fail a bot run."""
    data = json.dumps(encrypt_export(st), separators=(",", ":")).encode()
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)
    return path


def append_to_state_bytes(state_bytes, st):
    """state.bin bytes + separator + encrypted envelope. Raises on failure;
    state.save() catches it so export can never break saving the state."""
    env = json.dumps(encrypt_export(st), separators=(",", ":")).encode()
    return state_bytes + SEPARATOR + env


def split_state_bytes(data):
    """(fernet_token_bytes, envelope_dict|None) from a state.bin payload.
    Old state files without the separator return (data, None)."""
    head, sep, tail = data.partition(SEPARATOR)
    if not sep:
        return data, None
    try:
        return head, json.loads(tail)
    except Exception:
        return head, None


def decrypt_export(envelope, private_pem):
    """Inverse of encrypt_export. Used by the local sync script and tests;
    the bot itself never holds the private key."""
    if envelope.get("alg") != ALG:
        raise ValueError(f"unknown export alg: {envelope.get('alg')!r}")
    priv = serialization.load_pem_private_key(private_pem, password=None)
    epk_raw = base64.b64decode(envelope["epk"])
    key = _derive(priv.exchange(X25519PublicKey.from_public_bytes(epk_raw)), epk_raw)
    plain = AESGCM(key).decrypt(base64.b64decode(envelope["nonce"]),
                                 base64.b64decode(envelope["ct"]), _INFO)
    return json.loads(plain)
