"""备份加密的钥匙管理：假钥匙串，不碰真的 /usr/bin/security。"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import unittest

import _support  # noqa: F401  把 backend 加进 sys.path

import backup_crypto


class FakeKeychain:
    """假 security：有状态地记下存进去的钥匙。runner(args, timeout) -> 结果对象。

    fail_reads / fail_adds 是「下一次（或一直）用这个退出码失败」的队列；
    用 -1 表示一直用这个码失败。成功路径按 stored 的有无回 0 或 44。
    """

    def __init__(self, fail_reads=(), fail_adds=()):
        self.stored = None            # 钥匙串里现在有的十六进制
        self.fail_reads = list(fail_reads)
        self.fail_adds = list(fail_adds)
        self.calls = []               # (命令名, 参数)
        self.lock = threading.Lock()

    def _next_fail(self, codes):
        if not codes:
            return None
        if codes[0] == -1:
            return codes[0]
        return codes.pop(0)

    def __call__(self, args, timeout):
        with self.lock:
            cmd = args[1]
            self.calls.append((cmd, list(args)))
            if cmd == "find-generic-password":
                code = self._next_fail(self.fail_reads)
                if code is not None:
                    return self._reply(code)
                if self.stored is None:
                    return self._reply(backup_crypto.NOT_FOUND)
                return self._reply(0, self.stored.encode("utf-8"))
            hex_text = args[args.index("-w") + 1]
            code = self._next_fail(self.fail_adds)
            if code == backup_crypto.ALREADY_EXISTS:
                # 真钥匙串里已经有这条（别的写入方放的）：不覆盖，回 45
                self.stored = self.stored or hex_text
                return self._reply(code)
            if code is not None:
                return self._reply(code)
            self.stored = hex_text
            return self._reply(0)

    @staticmethod
    def _reply(code, out=b""):
        return type("R", (), {"returncode": code, "stdout": out, "stderr": b""})()

    def adds(self):
        return [list(a) for cmd, a in self.calls if cmd == "add-generic-password"]

    def read_count(self):
        return sum(1 for cmd, _a in self.calls if cmd == "find-generic-password")


class CryptoRoundTripTests(unittest.TestCase):
    KEY = bytes(range(32))

    def test_encrypt_then_decrypt_roundtrips(self):
        raw = b"hello backup \x00\xff bytes"
        blob = backup_crypto.encrypt(raw, "token.hex", self.KEY)
        self.assertTrue(blob.startswith(backup_crypto.MAGIC))
        self.assertEqual(len(blob), len(backup_crypto.MAGIC) + 12 + len(raw) + 16)
        self.assertEqual(backup_crypto.decrypt(blob, "token.hex", self.KEY), raw)

    def test_one_flipped_byte_fails(self):
        blob = bytearray(backup_crypto.encrypt(b"payload", "token.hex", self.KEY))
        blob[-1] ^= 0x01     # 改密文最后一个字节
        with self.assertRaises(backup_crypto.DecryptError):
            backup_crypto.decrypt(bytes(blob), "token.hex", self.KEY)

    def test_wrong_filename_aad_fails(self):
        blob = backup_crypto.encrypt(b"payload", "token.hex", self.KEY)
        with self.assertRaises(backup_crypto.DecryptError):
            backup_crypto.decrypt(blob, "devreg.hex", self.KEY)

    def test_plaintext_is_rejected_as_not_encrypted(self):
        with self.assertRaises(backup_crypto.DecryptError):
            backup_crypto.decrypt(b"plain text", "token.hex", self.KEY)


class KeyManagementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(backup_crypto.reset_cached_key)

    def accounts_dir(self):
        path = os.path.join(self.tmp, "accounts")
        os.makedirs(path, exist_ok=True)
        return path

    def seed_encrypted_file(self):
        path = os.path.join(self.accounts_dir(), "acct1")
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, "token.hex"), "wb") as f:
            f.write(backup_crypto.MAGIC + b"rest-of-blob")

    def test_key_generated_on_44(self):
        kc = FakeKeychain()
        key, state = backup_crypto.get_key(runner=kc, accounts_dir=self.accounts_dir())
        self.assertEqual(state, backup_crypto.OK)
        self.assertIsInstance(key, bytes)
        self.assertEqual(len(key), 32)
        # 写进钥匙串的就是这把钥匙的 64 位小写十六进制，命令不带 -U
        add = kc.adds()[0]
        self.assertNotIn("-U", add)
        self.assertEqual(add[add.index("-w") + 1], key.hex())
        self.assertEqual(key.hex(), key.hex().lower())
        # 再要一次：直接用内存里缓存的那把，不再碰钥匙串
        calls_before = kc.read_count()
        key2, state2 = backup_crypto.get_key(runner=kc, accounts_dir=self.accounts_dir())
        self.assertIs(key2, key)
        self.assertEqual(state2, backup_crypto.OK)
        self.assertEqual(kc.read_count(), calls_before)

    def test_other_exit_codes_never_generate(self):
        for code in (51, 52, 1, 36):
            backup_crypto.reset_cached_key()
            kc = FakeKeychain(fail_reads=(code,))
            key, state = backup_crypto.get_key(runner=kc, accounts_dir=self.accounts_dir())
            self.assertIsNone(key, code)
            self.assertEqual(state, backup_crypto.UNAVAILABLE, code)
            self.assertEqual(kc.adds(), [], f"退出码 {code} 不该生成钥匙")

    def test_no_generation_when_encrypted_files_exist(self):
        self.seed_encrypted_file()
        kc = FakeKeychain()
        key, state = backup_crypto.get_key(runner=kc, accounts_dir=self.accounts_dir())
        self.assertIsNone(key)
        self.assertEqual(state, backup_crypto.MISSING)
        self.assertEqual(kc.adds(), [], "已经有加密文件时 44 也不生成")

    def test_has_encrypted_files_tri_state(self):
        """False = 确实没有；True = 有 SKENC1；读不了的文件不算「没有」。"""
        self.assertIs(backup_crypto.has_encrypted_files(self.accounts_dir()), False)
        self.seed_encrypted_file()
        self.assertIs(backup_crypto.has_encrypted_files(self.accounts_dir()), True)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root 读得了 chmod 000 的文件")
    @unittest.skipIf(os.name == "nt", "chmod 000 does not make a file unreadable on Windows")
    def test_unreadable_file_with_44_never_generates(self):
        """accounts 下有读不了的文件（chmod 000，结束改回来）、钥匙串回 44：
        说不准有没有加密文件，绝不生成新钥匙（生成了原来的文件就永远解不开了）。"""
        path = os.path.join(self.accounts_dir(), "acct1", "token.hex")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"probably-encrypted")
        os.chmod(path, 0o000)
        self.addCleanup(os.chmod, path, 0o644)
        self.assertIsNone(backup_crypto.has_encrypted_files(self.accounts_dir()))
        kc = FakeKeychain()
        key, state = backup_crypto.get_key(runner=kc, accounts_dir=self.accounts_dir())
        self.assertIsNone(key)
        self.assertEqual(state, backup_crypto.UNAVAILABLE)
        self.assertEqual(kc.adds(), [], "说不准有没有加密文件时，44 也不生成")

    def test_duplicate_add_rereads_and_uses_existing(self):
        # 别的写入方已经放好了钥匙：我们的 add 撞 45，再读一次，用读到的
        kc = FakeKeychain(fail_adds=(backup_crypto.ALREADY_EXISTS,))
        key, state = backup_crypto.get_key(runner=kc, accounts_dir=self.accounts_dir())
        self.assertEqual(state, backup_crypto.OK)
        self.assertEqual(len(kc.adds()), 1)
        self.assertIsInstance(key, bytes)
        self.assertEqual(len(key), 32)

    def test_two_threads_generate_once(self):
        kc = FakeKeychain()
        results = []

        def worker():
            results.append(backup_crypto.get_key(runner=kc,
                                                 accounts_dir=self.accounts_dir()))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(len(results), 2)
        keys = {key.hex() for key, _state in results if key is not None}
        self.assertEqual(len(keys), 1, "两把不同的钥匙就说明生成了一次以上")
        self.assertEqual(len(kc.adds()), 1, "只生成一次")

    def test_failure_is_not_cached_but_later_success_is(self):
        kc1 = FakeKeychain(fail_reads=(52,))
        key, state = backup_crypto.get_key(runner=kc1, accounts_dir=self.accounts_dir())
        self.assertIsNone(key)
        self.assertEqual(state, backup_crypto.UNAVAILABLE)
        kc2 = FakeKeychain()
        key2, state2 = backup_crypto.get_key(runner=kc2, accounts_dir=self.accounts_dir())
        self.assertEqual(state2, backup_crypto.OK)
        self.assertEqual(len(key2), 32)
        # 下一次直接用缓存
        calls_before = kc2.read_count()
        backup_crypto.get_key(runner=kc2, accounts_dir=self.accounts_dir())
        self.assertEqual(kc2.read_count(), calls_before)

    def test_bad_hex_in_keychain_is_unavailable(self):
        kc = FakeKeychain()
        kc.stored = "zz-not-hex"     # 钥匙串里有记录但内容不对
        key, state = backup_crypto.get_key(runner=kc, accounts_dir=self.accounts_dir())
        self.assertIsNone(key)
        self.assertEqual(state, backup_crypto.UNAVAILABLE)
        self.assertEqual(kc.adds(), [], "有记录但坏了也不生成")


if __name__ == "__main__":
    unittest.main()
