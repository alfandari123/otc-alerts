"""Encrypted journal export: round-trip, no plaintext, failure isolation."""
import base64
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from bot import journal, journal_export


def make_keypair():
    priv = X25519PrivateKey.generate()
    pem = priv.private_bytes(serialization.Encoding.PEM,
                             serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    pub = base64.b64encode(priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    return pem, pub


def sample_state():
    st = {"journal": []}
    journal.record(st, "ZZTEST", "SEC", score=8, price=0.0012, vol_ratio=12.5,
                   title="Secret merger headline", item_id="sec:ZZTEST:1",
                   kind="news", now=1_700_000_000)
    return st


class TestJournalExport(unittest.TestCase):
    def test_round_trip(self):
        pem, pub = make_keypair()
        env = journal_export.encrypt_export(sample_state(), pub)
        out = journal_export.decrypt_export(env, pem)
        self.assertEqual(out["v"], 1)
        self.assertEqual(len(out["alerts"]), 1)
        a = out["alerts"][0]
        self.assertEqual(a["ticker"], "ZZTEST")
        self.assertEqual(a["score"], 8)
        self.assertEqual(a["price_at_alert"], 0.0012)

    def test_no_plaintext_in_envelope(self):
        _, pub = make_keypair()
        env = journal_export.encrypt_export(sample_state(), pub)
        blob = json.dumps(env)
        self.assertNotIn("ZZTEST", blob)
        self.assertNotIn("Secret merger", blob)
        self.assertNotIn("sec:ZZTEST", blob)

    def test_wrong_key_fails(self):
        _, pub = make_keypair()
        other_pem, _ = make_keypair()
        env = journal_export.encrypt_export(sample_state(), pub)
        with self.assertRaises(Exception):
            journal_export.decrypt_export(env, other_pem)

    def test_write_and_read_file(self):
        pem, pub = make_keypair()
        orig = journal_export.config.JOURNAL_EXPORT_PUBLIC_KEY
        journal_export.config.JOURNAL_EXPORT_PUBLIC_KEY = pub
        try:
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "journal_export.enc.json")
                journal_export.write_encrypted_export(sample_state(), path)
                with open(path, encoding="utf-8") as f:
                    raw = f.read()
                self.assertNotIn("ZZTEST", raw)
                out = journal_export.decrypt_export(json.loads(raw), pem)
                self.assertEqual(out["alerts"][0]["ticker"], "ZZTEST")
        finally:
            journal_export.config.JOURNAL_EXPORT_PUBLIC_KEY = orig

    def test_state_bytes_container_round_trip(self):
        pem, pub = make_keypair()
        orig = journal_export.config.JOURNAL_EXPORT_PUBLIC_KEY
        journal_export.config.JOURNAL_EXPORT_PUBLIC_KEY = pub
        try:
            token = b"gAAAAABfake-fernet-token_123="
            blob = journal_export.append_to_state_bytes(token, sample_state())
            self.assertNotIn(b"ZZTEST", blob)
            head, env = journal_export.split_state_bytes(blob)
            self.assertEqual(head, token)
            out = journal_export.decrypt_export(env, pem)
            self.assertEqual(out["alerts"][0]["ticker"], "ZZTEST")
            # old state files without the separator still parse
            head2, env2 = journal_export.split_state_bytes(token)
            self.assertEqual((head2, env2), (token, None))
        finally:
            journal_export.config.JOURNAL_EXPORT_PUBLIC_KEY = orig

    def test_state_save_load_with_export(self):
        from cryptography.fernet import Fernet
        from bot import config, state
        pem, pub = make_keypair()
        old_key, old_pub = config.STATE_KEY, config.JOURNAL_EXPORT_PUBLIC_KEY
        config.STATE_KEY = Fernet.generate_key().decode()
        config.JOURNAL_EXPORT_PUBLIC_KEY = pub
        cwd = os.getcwd()
        try:
            with tempfile.TemporaryDirectory() as d:
                os.chdir(d)
                st = state.fresh()
                st["journal"] = sample_state()["journal"]
                state.save(st)
                with open("state.bin", "rb") as f:
                    blob = f.read()
                self.assertNotIn(b"ZZTEST", blob)
                loaded = state.load()
                self.assertEqual(loaded["journal"][0]["sym"], "ZZTEST")
                _head, env = journal_export.split_state_bytes(blob)
                out = journal_export.decrypt_export(env, pem)
                self.assertEqual(out["alerts"][0]["ticker"], "ZZTEST")
        finally:
            os.chdir(cwd)
            config.STATE_KEY, config.JOURNAL_EXPORT_PUBLIC_KEY = old_key, old_pub

    def test_bad_public_key_raises_for_caller_to_catch(self):
        # main() wraps write_encrypted_export in try/except, so a broken key
        # must raise here rather than write a corrupt/plain file.
        orig = journal_export.config.JOURNAL_EXPORT_PUBLIC_KEY
        journal_export.config.JOURNAL_EXPORT_PUBLIC_KEY = "not-base64!!"
        try:
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "journal_export.enc.json")
                with self.assertRaises(Exception):
                    journal_export.write_encrypted_export(sample_state(), path)
                self.assertFalse(os.path.exists(path))
        finally:
            journal_export.config.JOURNAL_EXPORT_PUBLIC_KEY = orig


if __name__ == "__main__":
    unittest.main()
