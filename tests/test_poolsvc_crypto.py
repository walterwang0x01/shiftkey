"""poolsvc.crypto：加解密来回一致、篡改失败、密钥文件权限。"""
import os
import unittest

import _support  # noqa: F401  整进程防护（test_support_guard 要求每个测试文件都有）
import _poolsvc_support as S
from poolsvc import crypto


class CryptoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = S.make_tmp_dir()
        self.key_path, self.key = S.make_key_file(self.tmp)

    def test_round_trip(self):
        for text in ("tok-abc", "", "中文令牌" * 50, "x" * 10000):
            blob = crypto.encrypt(self.key, text, b"account:1")
            self.assertEqual(crypto.decrypt(self.key, blob, b"account:1").decode("utf-8"), text)

    def test_same_plaintext_gives_different_ciphertext(self):
        a = crypto.encrypt(self.key, "same")
        b = crypto.encrypt(self.key, "same")
        self.assertNotEqual(a, b)

    def test_tamper_any_byte_fails(self):
        blob = crypto.encrypt(self.key, "secret-token", b"a")
        for i in range(len(blob)):
            bad = bytearray(blob)
            bad[i] ^= 0x01
            with self.assertRaises(crypto.DecryptError, msg="byte %d" % i):
                crypto.decrypt(self.key, bytes(bad), b"a")

    def test_wrong_aad_or_key_fails(self):
        blob = crypto.encrypt(self.key, "secret-token", b"account:1")
        with self.assertRaises(crypto.DecryptError):
            crypto.decrypt(self.key, blob, b"account:2")
        with self.assertRaises(crypto.DecryptError):
            crypto.decrypt(os.urandom(32), blob, b"account:1")
        with self.assertRaises(crypto.DecryptError):
            crypto.decrypt(self.key, b"", b"account:1")

    def test_key_file_must_be_0600(self):
        self.assertEqual(os.stat(self.key_path).st_mode & 0o777, 0o600)
        for mode in (0o644, 0o640, 0o400, 0o666, 0o700):
            os.chmod(self.key_path, mode)
            with self.assertRaises(crypto.KeyFileError, msg=oct(mode)):
                crypto.load_key(self.key_path)
        os.chmod(self.key_path, 0o600)
        self.assertEqual(crypto.load_key(self.key_path), self.key)

    def test_missing_or_short_key_file_refused(self):
        with self.assertRaises(crypto.KeyFileError):
            crypto.load_key(os.path.join(self.tmp, "nope.key"))
        short = os.path.join(self.tmp, "short.key")
        fd = os.open(short, os.O_WRONLY | os.O_CREAT, 0o600)
        os.write(fd, b"123")
        os.close(fd)
        with self.assertRaises(crypto.KeyFileError):
            crypto.load_key(short)

    def test_symlink_key_refused(self):
        link = os.path.join(self.tmp, "link.key")
        os.symlink(self.key_path, link)
        with self.assertRaises(crypto.KeyFileError):
            crypto.load_key(link)

    def test_generate_never_overwrites(self):
        with self.assertRaises(FileExistsError):
            crypto.generate_key_file(self.key_path)
        self.assertEqual(crypto.load_key(self.key_path), self.key)

    def test_token_hash(self):
        t = crypto.new_token()
        self.assertGreaterEqual(len(t), 40)
        self.assertNotEqual(t, crypto.new_token())
        self.assertEqual(len(crypto.hash_token(t)), 64)
        self.assertNotIn(t, crypto.hash_token(t))


if __name__ == "__main__":
    unittest.main()
